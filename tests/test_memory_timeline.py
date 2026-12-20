"""S10 T14：大会话聚类与按需重算（memory/timeline.py）。

守的契约（`MEMORY.md` §9.0）：

- 1D 最大间隔切分，递归到段内最大间隔 < 2 小时；
- 结果物化在 memory_conversations，带代际标记（无新消息不重算）；
- 同步重算、幂等。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from aris.infra import paths
from aris.memory import timeline
from aris.memory.backends.lite import LiteBackend
from aris.memory.library import layout, registry, upgrade
from aris.memory.migrations import MigrationContext

BASE = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
CID = "c1"


def at(minutes: int) -> datetime:
    return BASE + timedelta(minutes=minutes)


# ---------------------------------------------------------------- 纯聚类


def test_splits_at_large_gap() -> None:
    segments = timeline.cluster_points([at(0), at(10), at(20), at(200), at(210), at(220)])
    assert [segment.count for segment in segments] == [3, 3]
    assert segments[0].ended_at == at(20)
    assert segments[1].started_at == at(200)


def test_recursive_multiple_segments() -> None:
    segments = timeline.cluster_points([at(0), at(5), at(300), at(305), at(600), at(605)])
    assert [segment.count for segment in segments] == [2, 2, 2]


def test_stops_below_two_hours() -> None:
    assert len(timeline.cluster_points([at(0), at(60), at(119)])) == 1


def test_exactly_two_hours_still_splits() -> None:
    """停止条件是「< 2 小时」,正好 2 小时仍要切。"""
    assert len(timeline.cluster_points([at(0), at(120)])) == 2


def test_empty_single_and_equal_timestamps() -> None:
    assert timeline.cluster_points([]) == []
    assert [segment.count for segment in timeline.cluster_points([at(0)])] == [1]
    same = timeline.cluster_points([at(0), at(0), at(0)])
    assert len(same) == 1 and same[0].count == 3


def test_score_peaks_at_largest_gap() -> None:
    values = [0.0, 10.0, 20.0, 200.0, 210.0, 220.0]
    scores = [timeline.split_score(values, m) for m in range(1, len(values))]
    assert scores.index(max(scores)) + 1 == 3  # 20 → 200 那道间隔


# ---------------------------------------------------------------- 物化与代际标记


@pytest.fixture
def lite_library(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    library_id = str(uuid.uuid4())
    path = layout.sqlite_path(library_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    backend = LiteBackend(path)
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.execute(
        "INSERT INTO memory_library (library_id, name, backend, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (library_id, "测试库", "lite", BASE.isoformat(), BASE.isoformat()),
    )
    backend._conn.commit()
    registry.close_all()
    try:
        yield library_id, backend
    finally:
        registry.close_all()
        backend.close()


def test_recompute_materializes_with_marker(lite_library) -> None:
    _, backend = lite_library
    points = [(at(0), "s1:1"), (at(10), "s1:2"), (at(200), "s2:1")]
    assert timeline.recompute(backend, CID, points=points, latest_ref="s2:1") == 2
    backend._conn.commit()
    rows = backend.list_conversations(CID)
    assert [row.message_count for row in rows] == [1, 2]  # 按 started_at 倒序
    assert all(row.covers_upto_id == "s2:1" for row in rows)


def test_recompute_is_idempotent_in_identity(lite_library) -> None:
    """重复重算同一批消息:段 id 不变(幂等),不是每次换 uuid。"""
    _, backend = lite_library
    points = [(at(0), "s1:1"), (at(200), "s2:1")]
    timeline.recompute(backend, CID, points=points, latest_ref="s2:1")
    backend._conn.commit()
    first = [row.conversation_id for row in backend.list_conversations(CID)]
    timeline.recompute(backend, CID, points=points, latest_ref="s2:1")
    backend._conn.commit()
    assert [row.conversation_id for row in backend.list_conversations(CID)] == first


def test_ensure_fresh_skips_without_new_messages(lite_library, monkeypatch) -> None:
    _, backend = lite_library
    timeline.recompute(backend, CID, points=[(at(0), "s1:1")], latest_ref="s1:1")
    backend._conn.commit()
    monkeypatch.setattr(timeline, "_latest_ref", lambda cid: "s1:1")
    monkeypatch.setattr(
        timeline,
        "_read_points",
        lambda cid: pytest.fail("代际标记一致时不该读取历史"),
    )
    rows = timeline.ensure_fresh(backend, CID)
    assert len(rows) == 1


def test_ensure_fresh_recomputes_on_new_messages(lite_library, monkeypatch) -> None:
    _, backend = lite_library
    timeline.recompute(backend, CID, points=[(at(0), "s1:1")], latest_ref="s1:1")
    backend._conn.commit()
    monkeypatch.setattr(timeline, "_latest_ref", lambda cid: "s2:9")
    monkeypatch.setattr(timeline, "_read_points", lambda cid: [(at(0), "s1:1"), (at(300), "s2:9")])
    rows = timeline.ensure_fresh(backend, CID)
    assert len(rows) == 2
    assert rows[0].covers_upto_id == "s2:9"
