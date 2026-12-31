"""S10 T15：主工具面收编、读写标注、命中与晋升（memory/tools.py）。

守的契约（`MEMORY.md` §4.3 / §7.2）：

- 读工具 read_only + concurrency_safe，写工具两者皆否；
- 维护会话里的检索不算命中（不写 memory_hits、不晋升）；
- 真实命中才写 hits / 续命；30 天 ≥5 个不同自然日 → 中期升长期；
- 工具名唯一（同一工具不重复声明）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from aris.infra import paths
from aris.memory.backends.base import EntryRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.library import registry, upgrade
from aris.memory.maintain.run import MaintenanceRun, activate
from aris.memory.migrations import MigrationContext
from aris.memory.scope import MemoryScope
from aris.memory.tools import (
    _record_hits,
    main_face_tools,
    memory_browse,
    memory_chunks,
    memory_mark_important,
    memory_open,
    memory_recall,
    memory_search,
)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
CID = "c1"


@pytest.fixture
def backend(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    conn = LiteBackend(tmp_path / "mem.sqlite")
    upgrade.run(conn._conn, MigrationContext(backend="lite", embedding_dim=0))
    conn._conn.commit()
    registry.close_all()
    try:
        yield conn
    finally:
        registry.close_all()
        conn.close()


@pytest.fixture
def in_maintenance(backend):
    run = MaintenanceRun(cid=CID, backend=backend, window_to=NOW + timedelta(days=1))
    with activate(run):
        yield run


def _seed_event(
    backend, content: str, *, preset: str = "mid", days_ago: int = 1, kind: str = "event"
) -> str:
    entry_id = str(uuid.uuid4())
    moment = NOW - timedelta(days=days_ago)
    backend.insert_entries(
        [
            EntryRow(
                entry_id=entry_id,
                cid=CID,
                preset=preset,
                kind=kind,
                content=content,
                brief=content[:10],
                occurred_from=moment,
                last_reinforced_at=moment,
                weight=128 if preset == "mid" else 2048,
                schema_version="v1",
            )
        ]
    )
    backend._conn.commit()
    return entry_id


# ---------------------------------------------------------------- 声明


def test_tool_names_are_unique_across_memory_faces() -> None:
    from aris.memory import memory_tools

    names = [spec.name for spec in memory_tools()]
    assert len(names) == len(set(names)), [n for n in names if names.count(n) > 1]
    assert "memory_search" in names and "memory_write_events" in names


def test_read_tools_parallel_write_tools_serial() -> None:
    specs = {spec.name: spec for spec in main_face_tools()}
    for name in (
        "memory_search",
        "memory_recall",
        "memory_browse",
        "memory_open",
        "memory_find_person",
    ):
        assert specs[name].read_only is True
        assert specs[name].concurrency_safe is True
    for name in ("memory_mark_important", "memory_update_fact", "memory_update_impression"):
        assert specs[name].read_only is False
        assert specs[name].concurrency_safe is False


# ---------------------------------------------------------------- 维护会话工具


def test_browse_open_and_search_in_maintenance(backend, in_maintenance) -> None:
    entry_id = _seed_event(backend, "季度预算已经定下来了")
    # 关键词通路同时查事件与总结类
    journal_id = _seed_event(backend, "季度预算总结", kind="fortnightly_journal")
    listed = memory_browse(limit=5)
    assert entry_id in [entry["entry_id"] for entry in listed["entries"]]
    opened = memory_open(entry_id)
    assert opened["content"] == "季度预算已经定下来了"
    found = memory_search("季度预算")
    assert {row["id"] for row in found["results"]} == {entry_id, journal_id}


def test_maintenance_search_does_not_record_hits(backend, in_maintenance) -> None:
    _seed_event(backend, "季度预算已经定下来了")
    memory_search("季度预算")
    row = backend._conn.execute("SELECT count(*) FROM memory_hits").fetchone()
    assert row[0] == 0


def test_recall_is_weighted_random_and_writes_nothing(backend, in_maintenance) -> None:
    _seed_event(backend, "第一件事")
    _seed_event(backend, "第二件事")
    result = memory_recall(limit=2)
    assert result["results"] and result["hint"]
    assert backend._conn.execute("SELECT count(*) FROM memory_hits").fetchone()[0] == 0


def test_chunks_listing(backend, in_maintenance) -> None:
    from aris.memory.backends.base import ChunkRow

    backend.insert_chunks([ChunkRow(chunk_id="", cid=CID, content="原文块", message_from=NOW)])
    backend._conn.commit()
    listed = memory_chunks(limit=5)
    assert [chunk["content"] for chunk in listed["chunks"]] == ["原文块"]


def test_mark_important_sets_core_preset(backend, in_maintenance) -> None:
    entry_id = _seed_event(backend, "很重要的事")
    result = memory_mark_important(entry_id)
    assert result["ok"] is True
    entry = backend.get_entry(CID, entry_id)
    assert entry.preset == "core" and entry.weight == 2048


# ---------------------------------------------------------------- 命中与晋升


def _item(entry: EntryRow):
    from aris.memory.recall.retrieve import RetrievedItem

    return RetrievedItem(
        item_id=entry.entry_id,
        kind=entry.kind,
        content=entry.content,
        occurred_from=entry.occurred_from,
        entry=entry,
    )


def test_real_hit_records_and_promotes_after_five_days(backend) -> None:
    entry_id = _seed_event(backend, "被反复想起的事")
    for day in range(5):
        backend.record_hits(CID, [entry_id], NOW - timedelta(days=day))
    backend._conn.commit()
    entry = backend.get_entry(CID, entry_id)
    _record_hits(MemoryScope(cid=CID, backend=backend), [_item(entry)], NOW)
    backend._conn.commit()
    promoted = backend.get_entry(CID, entry_id)
    assert promoted.preset == "long" and promoted.weight == 256


def test_real_hit_does_not_promote_below_threshold(backend) -> None:
    entry_id = _seed_event(backend, "偶尔想起")
    backend.record_hits(CID, [entry_id], NOW)
    backend._conn.commit()
    entry = backend.get_entry(CID, entry_id)
    _record_hits(MemoryScope(cid=CID, backend=backend), [_item(entry)], NOW)
    assert backend.get_entry(CID, entry_id).preset == "mid"


def test_uninitialized_library_hides_library_tools(monkeypatch) -> None:
    """DoD #8：未绑定记忆库时不暴露依赖库的记忆工具；笔记工具仍可用。"""
    from aris.behavior import ToolRegistry
    from aris.core.tools import ToolContext
    from aris.memory.tools import main_face_tools

    registry = ToolRegistry()
    for spec in main_face_tools():
        registry.register_spec(spec)

    monkeypatch.setattr("aris.memory.library.registry.library_id_for", lambda cid: None)
    names = {d.name for d in registry.definitions(ToolContext(cid="c1"))}
    assert "memory_search" not in names
    assert "memory_note_write" in names

    monkeypatch.setattr("aris.memory.library.registry.library_id_for", lambda cid: "lib-1")
    names = {d.name for d in registry.definitions(ToolContext(cid="c1"))}
    assert "memory_search" in names
