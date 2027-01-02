"""S11.2 T5：autorun 决策门控（gate 三档 / no_decision_action）与 agent 工具。"""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from aris.autorun import store as autorun_store
from aris.autorun import tools as autorun_tools
from aris.autorun.conf import AutorunConfig
from aris.autorun.gating import AutorunGateError, build_autorun_state, decide_autorun
from aris.core.connection.decision.conf import DecisionConfig, DecisionMode
from aris.core.tools import ToolContext
from support.marks import requires_pg


def _task(**kw) -> dict:
    base = {
        "id": "t1",
        "cid": "cid-agent",
        "name": "问候",
        "gate": "auto",
        "trigger_type": "cron",
        "trigger_expr": "0 9 * * *",
        "timezone": "Asia/Shanghai",
        "payload": {"prompt": "早上好"},
    }
    base.update(kw)
    return base


def _dcfg() -> DecisionConfig:
    cfg = DecisionConfig()
    cfg.mode = DecisionMode.DEDICATED
    cfg.model = "stub/decision"
    return cfg


def test_gate_never_skips_decision() -> None:
    called = []
    result = decide_autorun(
        _task(gate="never"),
        decide_fn=lambda state: called.append(1) or (False, False),
    )
    assert result is True and called == []


def test_gate_auto_allow_and_deny() -> None:
    assert decide_autorun(_task(), decide_fn=lambda s: (True, False)) is True
    assert decide_autorun(_task(), decide_fn=lambda s: (False, False)) is False


@pytest.mark.parametrize(
    ("action", "expected"),
    [("deliver", True), ("skip", False)],
)
def test_no_decision_action(action: str, expected: bool) -> None:
    acfg = AutorunConfig()
    acfg.no_decision_action = action
    assert (
        decide_autorun(_task(), autorun_config=acfg, decide_fn=lambda s: (False, True)) is expected
    )


def test_gate_always_strictly_fails_ignoring_no_decision_action() -> None:
    acfg = AutorunConfig()
    acfg.no_decision_action = "deliver"
    with pytest.raises(AutorunGateError, match="always"):
        decide_autorun(_task(gate="always"), autorun_config=acfg, decide_fn=lambda s: (False, True))


def test_invalid_no_decision_action_raises() -> None:
    acfg = AutorunConfig()
    acfg.no_decision_action = "unknown"
    with pytest.raises(AutorunGateError, match="非法"):
        decide_autorun(_task(), autorun_config=acfg, decide_fn=lambda s: (False, True))


def test_build_autorun_state_filters_tools_and_thinking(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aris.infra import paths

    char_dir = tmp_path / "characters" / "cid-agent"
    char_dir.mkdir(parents=True)
    (char_dir / "prompt.md").write_text("我是 Aris", encoding="utf-8")
    monkeypatch.setattr(paths, "characters_dir", lambda: tmp_path / "characters")

    dcfg = _dcfg()
    dcfg.persona_max_chars = 2
    rows = [
        {"kind": "user", "sender_label": "小明", "content": "你好"},
        {"kind": "assistant", "content": "嗨"},
        {"kind": "tool_call", "content": "should_not_appear"},
        {"kind": "compact", "content": "should_not_appear"},
    ]
    state = build_autorun_state(_task(), config=dcfg, recent_provider=lambda cid, limit: rows)
    assert state["persona"] == "我是"
    assert state["messages"] == [
        {"sender": "小明", "text": "你好"},
        {"sender": "", "text": "嗨"},
    ]
    assert state["task"]["prompt"] == "早上好"
    assert state["task"]["name"] == "问候"


@pytest.fixture()
def pg_agent_tasks(monkeypatch: pytest.MonkeyPatch):
    from psycopg.rows import dict_row

    from aris.store.db import connect as db_connect
    from aris.store.migrate import run as run_migrations

    def _dict_connect():
        conn = db_connect()
        conn.row_factory = dict_row
        conn.autocommit = True
        return conn

    monkeypatch.setattr(autorun_store, "bus_store_connect", _dict_connect)
    with closing(db_connect()) as conn:
        run_migrations(conn)
    yield
    with closing(_dict_connect()) as conn:
        conn.execute("DELETE FROM " + autorun_store.TASKS_TABLE + " WHERE cid = %s", ("cid-agent",))


def test_ai_tools_declarations() -> None:
    specs = autorun_tools.build_ai_tools()
    assert {s.name for s in specs} == {"task_create", "task_list", "task_cancel"}
    for spec in specs:
        assert spec.owner == "autorun" and spec.needs_context is True
    assert next(s for s in specs if s.name == "task_list").read_only is True


@requires_pg
def test_agent_tools_scope_to_own_cid_and_created_by(pg_agent_tasks) -> None:
    specs = {s.name: s for s in autorun_tools.build_ai_tools()}
    ctx = ToolContext(cid="cid-agent")

    created = specs["task_create"].fn(
        name="定时提醒",
        trigger_type="once",
        trigger_expr="2027-01-03T09:00:00+08:00",
        prompt="喝水",
        _context=ctx,
    )
    assert created.ok is True
    tid = json.loads(created.content)["id"]
    row = autorun_store.get_task(tid)
    assert row["created_by"] == "agent" and row["cid"] == "cid-agent"
    assert row["payload"] == {"prompt": "喝水"}

    listed = specs["task_list"].fn(_context=ctx)
    assert listed.ok is True and [t["id"] for t in json.loads(listed.content)] == [tid]
    # 其它 cid 看不到
    assert json.loads(specs["task_list"].fn(_context=ToolContext(cid="other")).content) == []

    # cli 创建的任务不可由 agent 取消
    manual = autorun_store.create_task(
        cid="cid-agent",
        name="手动",
        trigger_type="cron",
        trigger_expr="0 9 * * *",
        created_by="cli",
    )
    denied = specs["task_cancel"].fn(task_id=manual["id"], _context=ctx)
    assert denied.ok is False
    assert autorun_store.get_task(manual["id"]) is not None

    cancelled = specs["task_cancel"].fn(task_id=tid, _context=ctx)
    assert cancelled.ok is True
    assert autorun_store.get_task(tid) is None
