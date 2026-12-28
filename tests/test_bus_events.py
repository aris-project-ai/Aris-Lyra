"""Event 契约：订阅去重、同步分发、异常隔离与审计。"""

from __future__ import annotations

import pytest

from aris.core import audit
from aris.core.bus import reset
from aris.core.bus.chat import turn_finished


@pytest.fixture(autouse=True)
def _fresh_bus():
    from aris.serve import assemble

    reset()
    yield
    assemble()


def test_emit_calls_subscribers_with_typed_args() -> None:
    got: list[tuple[str | None, str, str]] = []
    turn_finished.subscribe(
        lambda cid, model_id, session_id: got.append((cid, model_id, session_id))
    )
    turn_finished.emit("c1", "m1", "s1")
    assert got == [("c1", "m1", "s1")]


def test_same_handler_subscribed_once() -> None:
    count = 0

    def handler(cid: str | None, model_id: str, session_id: str) -> None:
        nonlocal count
        count += 1

    turn_finished.subscribe(handler)
    turn_finished.subscribe(handler)
    turn_finished.emit("c", "m", "s")
    assert count == 1

    class Receiver:
        def __init__(self) -> None:
            self.calls = 0

        def on_finished(self, cid: str | None, model_id: str, session_id: str) -> None:
            self.calls += 1

    receiver = Receiver()
    turn_finished.subscribe(receiver.on_finished)
    turn_finished.subscribe(receiver.on_finished)
    turn_finished.emit("c", "m", "s")
    assert receiver.calls == 1


def test_handler_exception_is_isolated_and_audited() -> None:
    called: list[str] = []

    def bad(cid: str | None, model_id: str, session_id: str) -> None:
        called.append("bad")
        raise RuntimeError("boom")

    def good(cid: str | None, model_id: str, session_id: str) -> None:
        called.append("good")

    turn_finished.subscribe(bad)
    turn_finished.subscribe(good)
    turn_finished.emit("c", "m", "s")
    assert called == ["bad", "good"]

    records = [r for r in audit.query_recent() if r.target == "chat.turn_finished"]
    assert records[0].kind == audit.AuditKind.EVENT
    assert records[0].ok is False
    assert records[0].detail == "subscribers=2"


def test_emit_without_subscribers_is_audited_noop() -> None:
    turn_finished.emit("c", "m", "s")
    records = [r for r in audit.query_recent() if r.target == "chat.turn_finished"]
    assert records[0].ok is True
    assert records[0].detail == "subscribers=0"


def test_reset_clears_subscriptions() -> None:
    hits: list[int] = []
    turn_finished.subscribe(lambda cid, model_id, session_id: hits.append(1))
    reset()
    turn_finished.emit("c", "m", "s")
    assert hits == []
