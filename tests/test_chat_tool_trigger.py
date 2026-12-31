"""ToolContext.trigger 接线回归：chat 轮次路径必须把本轮触发源交给工具。

`send_message` 的 quote 与省略 target 时的来源回退都从 `ToolContext.trigger` 取值；
此前 chat 侧没有任何地方构造 `trigger=`，两个能力一直是空操作。
"""

from __future__ import annotations

from aris.chat import submit as chat_submit
from aris.chat.queue import MessageBatch
from aris.core.inbound import InboundMessage
from aris.core.tools import ToolContext


def _msg(trigger: str, **kw) -> InboundMessage:
    base = {
        "cid": "cid1",
        "platform": "matrix",
        "account_id": "main",
        "chat_id": "!r1:x",
        "chat_type": "private",
        "chat_label": "Matrix·小明",
        "sender_id": "@u:localhost",
        "sender_label": "小明",
        "event_id": "$e1",
        "text": "hi",
        "trigger": trigger,
    }
    base.update(kw)
    return InboundMessage(**base)


def test_trigger_snapshot_prefers_direct_or_mention() -> None:
    batch = MessageBatch(
        batch_id="b1",
        cid="cid1",
        source_key="matrix/!r1:x",
        messages=[
            _msg("probability", event_id="$e0"),
            _msg("mention", event_id="$e2", chat_type="group"),
            _msg("direct", event_id="$e3"),
        ],
    )
    snap = chat_submit._trigger_of(batch)
    assert snap is not None
    assert snap["event_id"] == "$e2"
    assert snap["alias"] == "Matrix·小明"
    assert snap["account_id"] == "main"
    assert snap["chat_id"] == "!r1:x"


def test_default_batch_executor_passes_turn_and_trigger(monkeypatch) -> None:
    seen: list[tuple] = []

    class _Session:
        def ask(self, text, **kwargs):
            seen.append((text, kwargs))
            return iter(["ok"])

    monkeypatch.setattr(chat_submit, "_session_for", lambda cid: _Session())
    batch = MessageBatch(
        batch_id="b7",
        cid="cid1",
        source_key="matrix/!r1:x",
        messages=[_msg("direct", event_id="$e9")],
    )
    chat_submit._default_batch_executor(batch)
    assert len(seen) == 1
    assert seen[0][1]["turn_id"] == "b7"
    assert seen[0][1]["tool_trigger"]["event_id"] == "$e9"
    assert seen[0][1]["platform"] == "matrix"
    assert seen[0][1]["source_header"].startswith("[matrix ")


def test_ask_passes_tool_context_to_loop(monkeypatch) -> None:
    from aris.behavior.loop import LoopEvent, LoopEventType
    from aris.behavior.runtime import get_runtime
    from aris.chat import session as chat_session

    captured: list[ToolContext] = []

    def fake_iter_events(messages, *, model_id, **kwargs):
        captured.append(kwargs["tool_context"])
        return iter(
            [
                LoopEvent(type=LoopEventType.DELTA, content="done"),
                LoopEvent(type=LoopEventType.DONE, content="done"),
            ]
        )

    runtime = get_runtime()
    monkeypatch.setattr(runtime.loop, "iter_events", fake_iter_events)
    monkeypatch.setattr(chat_session.ChatSession, "_maybe_rotate_idle", lambda self: None)
    monkeypatch.setattr(chat_session.ChatSession, "_maybe_compact", lambda self: None)
    monkeypatch.setattr(chat_session.ChatSession, "_build_request", lambda self, text: [])

    s = chat_session.ChatSession(cid="cid1", system_prompt="test")
    trigger = {"event_id": "$e1", "alias": "Matrix·小明", "platform": "matrix"}
    assert "".join(s.ask("你好", turn_id="b3", tool_trigger=trigger)) == "done"
    assert len(captured) == 1
    assert captured[0].cid == "cid1"
    assert captured[0].turn_id == "b3"
    assert captured[0].trigger == trigger
