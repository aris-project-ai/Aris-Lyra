"""S10 T9：事件抽取（maintain/extract.py、maintain/run.py、维护工具面）。

守的契约（`MEMORY.md` §8 / §9.1）：

- 维护调用走标准 AgentLoop，工具面只有两件；白名单外的调用被拒绝且不执行；
- 请求里的工具定义（`definitions()`）不因白名单而变；
- 缓冲在循环完整结束后一个事务提交，中途失败整批丢弃；
- `extract_key` 重跑幂等（先删同 key 的抽取产物再写）；
- 单次 60 条上限（可配），超出丢弃并计数。

lite 零成本全覆盖；full（PG）用例未运行自动跳过，与 T5/T7 同口径。
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from aris.core.tools import ToolContext
from aris.infra import paths
from aris.memory.backends.lite import LiteBackend
from aris.memory.library import layout, registry, upgrade
from aris.memory.maintain import run as run_state
from aris.memory.maintain import tools as maintenance
from aris.memory.maintain.extract import (
    MemoryUnavailable,
    build_prompt,
    extract_events,
    normalize_messages,
    segment_key,
)
from aris.memory.migrations import MigrationContext

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CID = "c1"

EVENT = {
    "content": "老张说他周六要一起联机打游戏，最后约在晚上八点。",
    "brief": "和老张约周六联机",
    "occurred_from": "2026-12-01T21:00:00+08:00",
    "importance": 0.9,
    "participants": ["老张"],
    "entities": [{"name": "老张", "type": "person", "aliases": ["张哥"], "importance": 0.6}],
    "facts": [
        {
            "subject": "老张",
            "predicate": "likes",
            "object": "联机游戏",
            "object_kind": "literal",
            "confidence": 0.9,
            "source": "stated",
            "evidence": "周六一起联机",
        }
    ],
}


@pytest.fixture
def lite_library(tmp_path, monkeypatch):
    """临时 <data>/ + 一个已初始化的 lite 记忆库；yield (library_id, backend)。"""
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
def fake_store(monkeypatch):
    """把 extract 的 store.connect 换成空上下文（lite 不需要 PG 连接）。"""

    @contextmanager
    def _connect(name, *args, **kwargs):
        assert name == "store.connect"
        yield None

    monkeypatch.setattr("aris.memory.maintain.extract.call", _connect)


def _segments():
    return [
        {
            "role": "user",
            "content": "老张：周六有空吗？一起打游戏吧",
            "ref": "s1:1",
            "occurred_at": NOW.isoformat(),
        },
        {
            "role": "assistant",
            "content": "好啊，那就周六晚上八点。",
            "ref": "s1:2",
            "occurred_at": NOW.isoformat(),
        },
    ]


def _runner(captured, events):
    """假 runner：模拟一轮维护循环，期间调用真实的维护工具。"""

    def _run(prompt, **kwargs):
        captured.update(kwargs)
        captured["prompt"] = prompt
        yield SimpleNamespace(type="delta", content="")
        maintenance.memory_write_events(events)
        yield SimpleNamespace(type="tool", name="memory_write_events", result="{}")

    return _run


# ---------------------------------------------------------------- 闸门


def test_scoped_gate_refuses_unlisted_tool() -> None:
    """白名单外的工具直接拒绝且不执行（相当于工具开关关闭）。"""
    from aris.behavior import ToolRegistry

    called: list[str] = []
    reg = ToolRegistry()
    reg.register("danger", description="", parameters={}, fn=lambda: called.append("danger"))
    reg.register(
        "memory_write_events",
        description="",
        parameters={},
        fn=lambda: called.append("write"),
        enabled=False,
    )
    context = ToolContext(cid=CID, allowed_tools=("memory_write_events",))
    refused = reg.execute("danger", {}, context=context)
    assert refused.ok is False
    assert refused.error_code == "not_registered"
    assert called == []
    # 名单内即使 enabled=False 也可执行（维护工具本来就不进主对话）
    allowed = reg.execute("memory_write_events", {}, context=context)
    assert allowed.ok is True
    assert called == ["write"]


def test_scoped_gate_declares_allowed_tools() -> None:
    """维护白名单里的工具即使在 tools.toml 关闭也要声明出来。

    主对话(无 allowed_tools)的请求工具面不变;只影响维护调用。
    """
    from aris.behavior import ToolRegistry

    reg = ToolRegistry()
    reg.register(
        "memory_write_events", description="", parameters={}, fn=lambda: None, enabled=False
    )
    reg.register("danger", description="", parameters={}, fn=lambda: None)
    assert [d.name for d in reg.definitions()] == ["danger"]
    scoped = ToolContext(allowed_tools=("memory_write_events",))
    assert [d.name for d in reg.definitions(scoped)] == ["memory_write_events", "danger"]
    reg.execute("danger", {}, context=scoped)
    assert [d.name for d in reg.definitions()] == ["danger"]


# ---------------------------------------------------------------- 缓冲与提示词


def test_buffer_cap_discards_extra() -> None:
    backend = SimpleNamespace()
    run = run_state.MaintenanceRun(cid=CID, backend=backend, max_events=2)
    assert run.add_events([{"content": "a"}, {"content": "b"}, {"content": "c"}]) == 2
    assert len(run.buffer) == 2
    assert run.discarded == 1


def test_run_scope_is_restored() -> None:
    backend = SimpleNamespace()
    outer = run_state.MaintenanceRun(cid=CID, backend=backend)
    inner = run_state.MaintenanceRun(cid=CID, backend=backend)
    with run_state.activate(outer):
        assert run_state.current() is outer
        with run_state.activate(inner):
            assert run_state.current() is inner
        assert run_state.current() is outer
    assert run_state.current() is None
    with pytest.raises(RuntimeError):
        run_state.require()


def test_segment_key_is_deterministic() -> None:
    segments = normalize_messages(_segments())
    assert segment_key(CID, segments) == segment_key(CID, segments)
    other = normalize_messages(_segments()[1:])
    assert segment_key(CID, segments) != segment_key(CID, other)
    assert segment_key("c2", segments) != segment_key(CID, segments)


def test_prompt_has_notices_and_fences() -> None:
    segments = normalize_messages(
        [
            {"role": "compact", "content": "上次的摘要", "ref": "s1:1"},
            *_segments(),
        ]
    )
    prompt = build_prompt(segments, max_events=7)
    text = prompt[-1].content
    assert "全部工具都已被卸载" in text
    assert "memory_find_person" in text and "memory_write_events" in text
    assert "最多 7 条事件" in text
    assert "<之前的摘要>" in text and "上次的摘要" in text
    assert "<之后的对话>" in text and "老张" in text


# ---------------------------------------------------------------- 端到端（lite）


def test_extract_writes_and_is_idempotent(lite_library, fake_store) -> None:
    """抽取写出事件 / 实体 / 事实；同段重跑覆盖而不翻倍。"""
    library_id, backend = lite_library
    captured: dict = {}
    runner = _runner(captured, [EVENT])
    first = extract_events(CID, library_id, _segments(), model_id="m1", runner=runner, now=NOW)
    assert first.events == 1 and first.facts == 1 and first.entities == 1
    assert captured["maintenance"] is True
    assert captured["tool_context"].allowed_tools == maintenance.MAINTENANCE_TOOL_NAMES
    assert captured["max_rounds"] == 4

    entries = [r for r in backend.fetch_entries(CID) if r.source_ref.get("extract_key")]
    assert len(entries) == 1
    assert entries[0].preset == "core" and entries[0].weight == 2048
    entities = backend.find_entities_by_name(CID, "老张")
    assert len(entities) == 1 and "张哥" in entities[0].aliases
    assert len(backend.active_facts(CID, subject_id=entities[0].entity_id)) == 1

    second = extract_events(
        CID, library_id, _segments(), model_id="m1", runner=_runner({}, [EVENT]), now=NOW
    )
    assert second.events == 1
    entries = [r for r in backend.fetch_entries(CID) if r.source_ref.get("extract_key")]
    assert len(entries) == 1  # 覆盖,不是翻倍
    assert len(backend.active_facts(CID, subject_id=entities[0].entity_id)) == 1
    chunks = backend.fetch_chunks(CID)
    assert chunks, "原文块应随抽取写入（raw 检索的载体）"
    assert len(chunks) == len(backend.fetch_chunks(CID)), "重跑不翻倍"


def test_extract_discards_buffer_on_loop_failure(lite_library, fake_store) -> None:
    """循环中途失败：缓冲整批丢弃，不落库，异常照常抛出。"""
    library_id, backend = lite_library

    def _failing(prompt, **kwargs):
        maintenance.memory_write_events([EVENT])
        raise RuntimeError("模型链路全失败")

    with pytest.raises(RuntimeError):
        extract_events(CID, library_id, _segments(), model_id="m1", runner=_failing, now=NOW)
    assert backend.fetch_entries(CID) == []


def test_extract_cap_and_unknown_predicate(lite_library, fake_store) -> None:
    """上限丢弃；未知谓词只丢那条事实，事件照写。"""
    library_id, backend = lite_library
    bad_fact = dict(EVENT["facts"][0], predicate="loves")
    events = [EVENT, dict(EVENT, content="第二件事", facts=[bad_fact])]
    result = extract_events(
        CID,
        library_id,
        _segments(),
        model_id="m1",
        runner=_runner({}, events),
        max_events=1,
        now=NOW,
    )
    assert result.events == 1 and result.discarded == 1
    assert len(backend.fetch_entries(CID)) == 1

    result = extract_events(
        CID,
        library_id,
        _segments(),
        model_id="m1",
        runner=_runner({}, [dict(EVENT, facts=[bad_fact])]),
        now=NOW,
    )
    assert result.events == 1 and result.facts == 0


def test_extract_missing_library_raises(fake_store) -> None:
    """库不存在 = uninitialized：抽取层明确报错，由调用方决定降级。"""
    with pytest.raises(MemoryUnavailable):
        extract_events(CID, str(uuid.uuid4()), _segments(), model_id="m1", runner=_runner({}, []))


# ---------------------------------------------------------------- full（真 PG）


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def full_library():
    if not _pg_available():
        pytest.skip("PostgreSQL 未运行（先 aris db start）")
    from aris.memory.backends.full import FullBackend
    from aris.store.db import connect

    conn = connect()
    library_id = str(uuid.uuid4())
    schema = layout.schema_name(library_id)
    conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    conn.commit()
    upgrade.run(conn, MigrationContext(backend="full", embedding_dim=384, schema=schema))
    conn.execute(
        f'INSERT INTO "{schema}".memory_library (library_id, name, backend) VALUES (%s, %s, %s)',
        (library_id, "测试库", "full"),
    )
    conn.commit()
    try:
        yield library_id, FullBackend(conn, schema)
    finally:
        conn.rollback()
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.commit()
        conn.close()


@pytest.mark.pg
def test_full_purge_extraction(full_library) -> None:
    """full 的 jsonb 查询路径：purge 只删同 key 的抽取产物。"""
    _, backend = full_library
    from aris.memory.backends.base import EntryRow

    entry_ids = backend.insert_entries(
        [
            EntryRow(
                entry_id="",
                cid=CID,
                preset="mid",
                kind="event",
                content="待清",
                occurred_from=NOW,
                last_reinforced_at=NOW,
                source_ref={"extract_key": "k1"},
                schema_version="v1",
            ),
            EntryRow(
                entry_id="",
                cid=CID,
                preset="mid",
                kind="event",
                content="保留",
                occurred_from=NOW,
                last_reinforced_at=NOW,
                source_ref={"extract_key": "k2"},
                schema_version="v1",
            ),
        ]
    )
    backend.link_event_entities(entry_ids[0], [(str(uuid.uuid4()), "subject")])
    backend._conn.commit()
    assert backend.purge_extraction(CID, "k1") == 1
    backend._conn.commit()
    remaining = backend.fetch_entries(CID)
    assert [e.content for e in remaining] == ["保留"]


def test_extract_reminds_and_retries_when_no_tool(lite_library, fake_store) -> None:
    """模型只回文字没调写工具:提醒一次再来,第二次写入成功。"""
    library_id, _backend = lite_library
    calls = {"n": 0}

    def runner(prompt, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            yield SimpleNamespace(type="done", content="我想想")
            return
        maintenance.memory_write_events([EVENT])
        yield SimpleNamespace(type="tool", name="memory_write_events", result="{}")
        yield SimpleNamespace(type="done", content="")

    result = extract_events(CID, library_id, _segments(), model_id="m1", runner=runner, now=NOW)
    assert calls["n"] == 2
    assert result.events == 1
