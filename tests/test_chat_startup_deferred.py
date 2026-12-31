"""S10.6 T3：lazy 首次启动时 chat.submit 入队等待与角色级报错回执。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from aris.chat import submit as submit_mod
from aris.chat.queue import InboundMessage, reset_registry


class _Contract:
    def __init__(self, fn=None, *, bound: bool = True) -> None:
        self._fn = fn
        self.bound = bound

    def __call__(self, *args, **kwargs):
        return self._fn(*args, **kwargs) if self._fn else None


@pytest.fixture
def _env(monkeypatch: pytest.MonkeyPatch):
    reset_registry()
    submit_mod._reset_for_tests()
    monkeypatch.setattr(submit_mod, "STARTUP_POLL_INTERVAL", 0.01)
    state = {"state": "idle", "reason": ""}
    ready = {"value": False}
    triggered: list[int] = []
    sent: list[tuple] = []
    role_text = {"value": "角色级错误文案"}
    settings = SimpleNamespace(llm_error_mode="custom", llm_error_text="全局错误文案")
    monkeypatch.setattr(submit_mod, "bus_store_ready", _Contract(lambda: ready["value"]))
    monkeypatch.setattr(submit_mod, "bus_store_startup_state", _Contract(lambda: dict(state)))
    monkeypatch.setattr(
        submit_mod, "bus_store_ensure_started", _Contract(lambda: triggered.append(1))
    )
    monkeypatch.setattr(
        submit_mod, "bus_character_error_text", _Contract(lambda cid: role_text["value"])
    )
    monkeypatch.setattr(
        submit_mod, "bus_platforms_send", _Contract(lambda *a, **k: sent.append((a, k)))
    )
    monkeypatch.setattr(submit_mod, "get_settings", lambda: settings)
    batches: list = []
    submit_mod.set_executors(lambda b: batches.append(b), lambda c: None)
    return SimpleNamespace(
        state=state,
        ready=ready,
        triggered=triggered,
        sent=sent,
        role_text=role_text,
        settings=settings,
        batches=batches,
    )


def _message() -> InboundMessage:
    return InboundMessage(
        cid="cid1",
        platform="matrix",
        account_id="a1",
        chat_id="!room:local",
        chat_type="direct",
        chat_label="测试",
        sender_id="u1",
        sender_label="开发者",
        event_id="evt-1",
        text="你好",
    )


def test_deferred_message_waits_and_dispatches_on_ready(_env) -> None:
    """待用时受理并入队，闸门挂住；启动就绪后自动放行。"""
    result = submit_mod.submit(_message())
    assert result.accepted is True
    assert result.batch_id
    assert len(_env.triggered) == 1
    assert _env.batches == []
    _env.state["state"] = "ready"
    _env.ready["value"] = True
    import time

    for _ in range(100):
        if _env.batches:
            break
        time.sleep(0.01)
    assert len(_env.batches) == 1
    assert _env.batches[0].messages[0].text == "你好"


def test_startup_failure_delivers_role_error_text(_env) -> None:
    """启动失败时按角色级文案回执来源，不执行排队批次。"""
    _env.state.update(state="failed", reason="port blocked")
    assert submit_mod.submit(_message()).accepted is True
    import time

    for _ in range(100):
        if _env.sent:
            break
        time.sleep(0.01)
    assert len(_env.sent) == 1
    assert _env.sent[0][0] == ("", "角色级错误文案")
    assert _env.sent[0][1] == {"account_id": "a1", "chat_id": "!room:local"}
    assert _env.batches == []


def test_startup_failure_falls_back_to_global_and_off_mode(_env) -> None:
    """角色未配回落全局；off 模式静默不发。"""
    _env.role_text["value"] = None
    _env.state.update(state="failed", reason="boom")
    assert submit_mod.submit(_message()).accepted is True
    import time

    for _ in range(100):
        if _env.sent:
            break
        time.sleep(0.01)
    assert _env.sent[0][0][1] == "全局错误文案"

    _env.sent.clear()
    submit_mod._reset_for_tests()
    _env.settings.llm_error_mode = "off"
    assert submit_mod.submit(_message()).accepted is True
    time.sleep(0.08)
    assert _env.sent == []


def test_explicit_skip_still_rejects(_env) -> None:
    """--skip store.db 等非 lazy 情况仍立即返回 store_unavailable。"""
    _env.state["state"] = "ready"
    result = submit_mod.submit(_message())
    assert result.accepted is False
    assert result.reason == "store_unavailable"
    assert _env.batches == []
