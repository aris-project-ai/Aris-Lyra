"""S10 T11：两周记（maintain/fortnightly.py、两周记专用工具集）。

守的契约（`MEMORY.md` §9.3）：

- 轮末判定 + 1 小时节流 + 失败冷却；
- 窗口锚点 = 最近一篇两周记；早退（不满 14 个日历天）、密集、无原料都跳过；
- 独立维护上下文（不建 chat_sessions 行）；
- 必须调用写工具、多次 = 完全覆盖、空 = 失败、没写只 warning 不抛错。
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from aris.infra import paths
from aris.memory.backends.base import EntryRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.conf import MemoryConfig
from aris.memory.library import layout, registry, upgrade
from aris.memory.maintain import fortnightly
from aris.memory.maintain import tools as maintenance
from aris.memory.migrations import MigrationContext
from aris.memory.tools import memory_browse

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
CID = "c1"


@pytest.fixture(autouse=True)
def _clean_state():
    fortnightly.reset_state()
    yield
    fortnightly.reset_state()
    registry.close_all()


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
def fake_store(monkeypatch):
    @contextmanager
    def _connect():
        yield None

    monkeypatch.setattr("aris.memory.maintain.fortnightly.bus_store_connect", _connect)


@pytest.fixture
def ready(lite_library, monkeypatch):
    """默认把「活跃天够、不密集、已绑定库」都放行，用例只测自己关心的那一维。"""
    library_id, _ = lite_library
    monkeypatch.setattr("aris.memory.maintain.fortnightly.library_id_for", lambda cid: library_id)
    monkeypatch.setattr(
        "aris.memory.maintain.fortnightly._active_days", lambda cid, since, until: 14
    )
    monkeypatch.setattr("aris.memory.maintain.fortnightly._is_dense", lambda cid, now: False)
    monkeypatch.setattr("aris.memory.maintain.fortnightly._journal_model", lambda cid: None)


def _seed(backend: LiteBackend, kind: str, days_ago: int, content: str = "正文") -> str:
    entry_id = str(uuid.uuid4())
    backend.insert_entries(
        [
            EntryRow(
                entry_id=entry_id,
                cid=CID,
                preset="mid",
                kind=kind,
                content=content,
                occurred_from=NOW - timedelta(days=days_ago),
                last_reinforced_at=NOW - timedelta(days=days_ago),
                schema_version="v1",
            )
        ]
    )
    backend._conn.commit()
    return entry_id


def _runner(captured: dict, writes: list[str]):
    def _run(messages, **kwargs):
        captured.update(kwargs)
        captured["messages"] = list(messages)
        yield SimpleNamespace(type="delta", content="")
        memory_browse(limit=5)
        for text in writes:
            maintenance.memory_write_fortnightly_journal(text)
        yield SimpleNamespace(type="done", content="完成")

    return _run


def _never(*args, **kwargs):
    raise AssertionError("runner 不该被调用")


# ---------------------------------------------------------------- 正常写入


def test_writes_journal_and_overwrites(lite_library, fake_store, ready) -> None:
    """跑完写一条两周记；多次调用只留最后一次；source_ref 记窗口与事件 id。"""
    _library_id, backend = lite_library
    _seed(backend, "fortnightly_journal", 20, "上一篇")
    event_id = _seed(backend, "event", 15, "这两周的事件")
    captured: dict = {}
    text = fortnightly.maybe_run(
        CID,
        model_id="m1",
        now=NOW,
        runner=_runner(captured, ["第一稿", "最终稿"]),
    )
    assert text == "最终稿"
    # 工具面与维护标记
    assert captured["tool_context"].allowed_tools == maintenance.FORTNIGHTLY_TOOL_NAMES
    assert captured["maintenance"] is True
    assert captured["max_rounds"] == 6
    # 窗口从锚点起
    run_entries = backend.fetch_entries(CID, kinds=("fortnightly_journal",), limit=1)
    assert run_entries[0].content == "最终稿"
    assert event_id in run_entries[0].source_ref["entry_ids"]


def test_throttle_after_check(lite_library, fake_store, ready) -> None:
    """检查过后 1 小时内不再检查（哪怕条件仍满足）。"""
    _, backend = lite_library
    _seed(backend, "event", 15)
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_runner({}, ["稿"]))
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_never) is None


# ---------------------------------------------------------------- 跳过条件


def test_anchor_recent_early_exit(lite_library, fake_store, ready) -> None:
    """锚点距今不满 14 个日历天：连历史都不读，直接跳过。"""
    _, backend = lite_library
    _seed(backend, "fortnightly_journal", 5)
    _seed(backend, "event", 3)
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_never) is None


def test_dense_input_skips(lite_library, fake_store, ready, monkeypatch) -> None:
    _, backend = lite_library
    _seed(backend, "event", 15)
    monkeypatch.setattr("aris.memory.maintain.fortnightly._is_dense", lambda cid, now: True)
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_never) is None


def test_not_enough_active_days_skips(lite_library, fake_store, ready, monkeypatch) -> None:
    _, backend = lite_library
    _seed(backend, "event", 15)
    monkeypatch.setattr(
        "aris.memory.maintain.fortnightly._active_days", lambda cid, since, until: 13
    )
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_never) is None


def test_no_material_skips(lite_library, fake_store, ready) -> None:
    """窗口内没有事件：跳过，不写两周记。"""
    _, backend = lite_library
    _seed(backend, "fortnightly_journal", 20)
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_never) is None
    assert len(backend.fetch_entries(CID, kinds=("fortnightly_journal",))) == 1


def test_switch_off_skips(lite_library, fake_store, ready, monkeypatch) -> None:
    _, backend = lite_library
    _seed(backend, "event", 15)
    cfg = MemoryConfig()
    cfg.fortnightly.enabled = False
    monkeypatch.setattr("aris.memory.maintain.fortnightly.get_memory_config", lambda: cfg)
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_never) is None


def test_unbound_library_skips(lite_library, fake_store, monkeypatch) -> None:
    """角色没绑记忆库：跳过（T16 前是常态）。"""
    monkeypatch.setattr("aris.memory.maintain.fortnightly.library_id_for", lambda cid: None)
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_never) is None


# ---------------------------------------------------------------- 失败语义


def test_no_write_tool_is_failure_not_exception(lite_library, fake_store, ready) -> None:
    """没调用写工具：提醒后仍没写 → warning + 冷却；不写空、不抛错。"""
    _, backend = lite_library
    _seed(backend, "event", 15)
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_runner({}, [])) is None
    assert backend.fetch_entries(CID, kinds=("fortnightly_journal",)) == []
    # 冷却中：即使条件满足也不再跑
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_never) is None


def test_empty_write_is_failure(lite_library, fake_store, ready) -> None:
    _, backend = lite_library
    _seed(backend, "event", 15)
    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_runner({}, [""])) is None
    assert backend.fetch_entries(CID, kinds=("fortnightly_journal",)) == []


def test_runner_error_only_warns(lite_library, fake_store, ready) -> None:
    """维护循环抛错：只 warning + 冷却，不影响调用方。"""
    _, backend = lite_library
    _seed(backend, "event", 15)

    def _boom(messages, **kwargs):
        raise RuntimeError("模型链路失败")
        yield  # pragma: no cover

    assert fortnightly.maybe_run(CID, model_id="m1", now=NOW, runner=_boom) is None


def test_on_turn_finished_swallows_errors(monkeypatch) -> None:
    monkeypatch.setattr(
        "aris.memory.maintain.fortnightly.maybe_run",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    fortnightly.on_turn_finished(CID, "m1", "s1")  # 不抛


def test_throttle_and_cooldown_are_per_cid() -> None:
    """多角色各算各的：一个角色的检查窗口 / 失败冷却不影响别人。"""
    assert not fortnightly._throttled("c1", 100.0)
    assert fortnightly._throttled("c1", 101.0)  # c1 在检查窗口内
    assert not fortnightly._throttled("c2", 101.0)  # c2 不受 c1 影响

    fortnightly._cooldown_until["c1"] = 5000.0
    assert fortnightly._throttled("c1", 3800.0)  # 过了检查窗口，但 c1 在冷却
    assert not fortnightly._throttled("c2", 3800.0)  # c2 不在冷却
