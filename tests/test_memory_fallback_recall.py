"""S10 T15：兜底主动检索与随机回忆（recall/spontaneous.py、recall/state.py）。

守的契约（`MEMORY.md` §6.2）：

- 距上次检索超过 fallback_hours 才兜底；结果只注入、不写库；
- 随机回忆要同时满足轮末、间隔、空闲三个条件；1~2 条加权随机；不写库；
- 待注入内容只取一次。
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from aris.infra import paths
from aris.memory.backends.base import EntryRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.library import layout, registry, upgrade
from aris.memory.migrations import MigrationContext
from aris.memory.recall import spontaneous, state

NOW = datetime.now(UTC)
CID = "c1"


@pytest.fixture(autouse=True)
def clean_state():
    state.reset()
    yield
    state.reset()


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
        (library_id, "测试库", "lite", NOW.isoformat(), NOW.isoformat()),
    )
    backend._conn.commit()
    registry.close_all()
    try:
        yield library_id, backend
    finally:
        registry.close_all()
        backend.close()


@pytest.fixture
def wired(lite_library, monkeypatch):
    """把总线换成:library_for 给库、store.connect 给空上下文。"""
    library_id, backend = lite_library

    # fallback 用普通返回值、store 用上下文:分开处理
    def _dispatch(name, *args, **kwargs):
        if name == "memory.library_for":
            return library_id

        @contextmanager
        def _connect():
            yield None

        return _connect()

    monkeypatch.setattr(spontaneous, "call", _dispatch)
    return library_id, backend


def _seed_event(backend, content: str, *, days_ago: int = 1, kind: str = "event") -> str:
    entry_id = str(uuid.uuid4())
    moment = NOW - timedelta(days=days_ago)
    backend.insert_entries(
        [
            EntryRow(
                entry_id=entry_id,
                cid=CID,
                preset="core",
                kind=kind,
                content=content,
                occurred_from=moment,
                last_reinforced_at=moment,
                weight=2048,
                schema_version="v1",
            )
        ]
    )
    backend._conn.commit()
    return entry_id


# ---------------------------------------------------------------- 兜底检索


def test_fallback_injects_once_then_waits(monkeypatch, wired) -> None:
    _, backend = wired
    _seed_event(backend, "很久以前聊过预算", kind="fortnightly_journal")
    text = spontaneous.fallback_context(CID, "预算")
    assert text.startswith(spontaneous.FALLBACK_LABEL)
    assert "预算" in text
    # 兜底也算一次检索:马上再调不再注入
    assert spontaneous.fallback_context(CID, "预算") == ""


def test_fallback_respects_interval(monkeypatch, wired) -> None:
    state.mark_search(CID, datetime.now(UTC))
    assert spontaneous.fallback_context(CID, "任何问题") == ""


def test_fallback_without_library_is_empty(monkeypatch) -> None:
    monkeypatch.setattr(spontaneous, "call", lambda name, *a, **k: None)
    assert spontaneous.fallback_context(CID, "问题") == ""


# ---------------------------------------------------------------- 随机回忆


def test_recall_sets_pending_once(monkeypatch, wired) -> None:
    _, backend = wired
    _seed_event(backend, "突然想到的事")
    monkeypatch.setattr(spontaneous, "_human_count_since", lambda cid, since, until: 0)
    text = spontaneous.maybe_recall(CID)
    assert text and text.startswith(spontaneous.RECALL_LABEL)
    assert state.take_pending_recall(CID) == text
    assert state.take_pending_recall(CID) == ""  # 只注入一次


def test_recall_respects_interval(monkeypatch, wired) -> None:
    state.mark_recall(CID, datetime.now(UTC))
    monkeypatch.setattr(spontaneous, "_human_count_since", lambda cid, since, until: 0)
    assert spontaneous.maybe_recall(CID) is None


def test_recall_skips_when_input_dense(monkeypatch, wired) -> None:
    _, backend = wired
    _seed_event(backend, "某件事")
    monkeypatch.setattr(spontaneous, "_human_count_since", lambda cid, since, until: 6)
    assert spontaneous.maybe_recall(CID) is None
