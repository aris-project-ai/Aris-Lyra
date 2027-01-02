"""S11.2 T2：平台 decision_batch 攒批决策（§4.4 / §8.9 / §4.12）。"""

from __future__ import annotations

import datetime
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from aris.core.inbound import InboundMessage
from aris.platforms.aliases import AliasBook
from aris.platforms.contract import Inbound
from aris.platforms.decision import (
    DecisionBatcher,
    DecisionBuffer,
    build_state,
    reset_batcher,
)
from aris.platforms.gating import evaluate
from aris.platforms.inbound import deliver
from aris.service.chat import submit as bus_chat_submit


def _msg(
    text: str,
    *,
    event_id: str = "e1",
    chat_id: str = "!r1:x",
    sender_label: str = "小明",
    cid: str = "cid1",
    trigger: str = "probability",
) -> InboundMessage:
    return InboundMessage(
        cid=cid,
        platform="Matrix",
        account_id="main",
        chat_id=chat_id,
        chat_type="group",
        chat_label="摸鱼群",
        sender_id="@bob:x",
        sender_label=sender_label,
        event_id=event_id,
        text=text,
        occurred_at=datetime.datetime(2027, 1, 1, 12, 0, 0),
        trigger=trigger,
    )


def _batcher(**overrides: Any) -> tuple[DecisionBatcher, list[str]]:
    """造一个不调真模型 / 真库的攒批器，记录 flush 与 submit 调用。"""
    from aris.core.connection.decision.conf import DecisionConfig, DecisionMode

    config = DecisionConfig()
    config.mode = DecisionMode.DEDICATED
    config.model = "stub/decision"
    config.batch_window = 0.05
    config.batch_max = 8
    config.min_interval = 0.0
    config.max_per_minute = 100
    for key, value in overrides.items():
        setattr(config, key, value)
    calls: list[str] = []
    submitted: list[list[InboundMessage]] = []
    flushed: list[list[InboundMessage]] = []

    def decide_fn(state, job):
        calls.append("decide")
        return (True, False)  # 说

    def submit_fn(message):
        submitted.append([message])
        calls.append("submit")

    def flush_fn(cid, stale):
        flushed.append(list(stale))
        calls.append("flush")
        return len(stale)

    batcher = DecisionBatcher(
        config,
        decide_fn=decide_fn,
        submit_fn=submit_fn,
        flush_fn=flush_fn,
    )
    return batcher, calls


def test_buffer_rolling_and_dedup() -> None:
    buf = DecisionBuffer(3)
    for i in range(5):
        buf.feed(_msg(f"m{i}", event_id=f"e{i}"))
    buf.feed(_msg("dup", event_id="e4"))  # 重复 event_id 忽略
    snap = buf.snapshot()
    assert [m.text for m in snap] == ["m2", "m3", "m4"]
    assert [m.sender_label for m in snap] == ["小明"] * 3
    first = buf.take_unflushed()
    assert [m.text for m in first] == ["m2", "m3", "m4"]
    assert buf.take_unflushed() == []  # 冲刷幂等


def test_gating_decision_batch_never_rolls_dice(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aris.platforms.gating.random.random", lambda: 0.0)
    verdict = evaluate(
        gate="decision_batch",
        trigger="probability",
        is_reply_to_bot=False,
        probability=1.0,
    )
    assert not verdict.allowed and "待判" in verdict.reason
    triggered = evaluate(
        gate="decision_batch",
        trigger="mention",
        is_reply_to_bot=False,
        probability=0.0,
    )
    assert triggered.allowed and triggered.trigger == "mention"


def test_build_state_has_persona_and_batch_marker(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aris.core.connection.decision.conf import DecisionConfig
    from aris.infra import paths

    char_dir = tmp_path / "characters" / "cid1"
    char_dir.mkdir(parents=True)
    (char_dir / "prompt.md").write_text("我是赛博生命Aris", encoding="utf-8")
    monkeypatch.setattr(paths, "characters_dir", lambda: tmp_path / "characters")

    config = DecisionConfig()
    config.persona_max_chars = 5
    batch = _msg("m2", event_id="e2")
    state = build_state(config, "cid1", "摸鱼群", [_msg("m1", event_id="e1"), batch], [batch])
    assert state["persona"] == "我是赛博生"
    assert state["chat"] == {"label": "摸鱼群"}
    assert state["messages"] == [
        {"sender": "小明", "text": "m1", "in_batch": False},
        {"sender": "小明", "text": "m2", "in_batch": True},
    ]


def test_allow_flushes_buffer_then_submits() -> None:
    batcher, calls = _batcher()
    flushed: list[list[InboundMessage]] = []
    submitted: list[InboundMessage] = []
    batcher._flush_fn = lambda cid, stale: (flushed.append(list(stale)), len(stale))[1]
    batcher._submit_fn = lambda m: submitted.append(m)

    batcher.feed(_msg("old", event_id="e0"), chat_key="Matrix/!r1:x")
    batcher.enqueue(
        _msg("new", event_id="e1"),
        chat_key="Matrix/!r1:x",
        probability=0.0,
        chat_label="摸鱼群",
    )
    batcher.start()
    deadline = time.monotonic() + 2.0
    while not submitted and time.monotonic() < deadline:
        time.sleep(0.01)
    batcher.stop()
    assert [m.text for m in flushed[0]] == ["old"]
    assert [m.text for m in submitted] == ["new"]
    assert calls.count("decide") == 1


def test_deny_does_not_flush_or_submit() -> None:
    batcher, _ = _batcher()
    flushed: list[list[InboundMessage]] = []
    submitted: list[InboundMessage] = []
    batcher._decide_fn = lambda state, job: (False, False)
    batcher._flush_fn = lambda cid, stale: (flushed.append(list(stale)), len(stale))[1]
    batcher._submit_fn = lambda m: submitted.append(m)

    batcher.feed(_msg("old", event_id="e0"), chat_key="Matrix/!r1:x")
    new_msg = _msg("new", event_id="e1")
    batcher.feed(new_msg, chat_key="Matrix/!r1:x")
    batcher.enqueue(new_msg, chat_key="Matrix/!r1:x", probability=0.0)
    decided = threading.Event()
    base_decide = batcher._decide_fn
    batcher._decide_fn = lambda state, job: (base_decide(state, job), decided.set())[0]
    batcher.start()
    assert decided.wait(timeout=2.0)
    time.sleep(0.05)
    batcher.stop()
    assert flushed == [] and submitted == []
    # 缓冲仍滚动：判不说不丢上下文
    assert [m.text for m in batcher._snapshot("Matrix/!r1:x")] == ["old", "new"]


def test_degraded_falls_back_to_probability(monkeypatch: pytest.MonkeyPatch) -> None:
    batcher, _ = _batcher()
    monkeypatch.setattr("aris.platforms.decision.random.random", lambda: 0.1)
    submitted: list[InboundMessage] = []
    batcher._decide_fn = lambda state, job: (False, True)  # 降级
    batcher._submit_fn = lambda m: submitted.append(m)

    batcher.enqueue(_msg("new", event_id="e1"), chat_key="Matrix/!r1:x", probability=0.5)
    batcher.start()
    deadline = time.monotonic() + 2.0
    while not submitted and time.monotonic() < deadline:
        time.sleep(0.01)
    batcher.stop()
    assert [m.text for m in submitted] == ["new"]


def test_throttle_is_per_chat() -> None:
    batcher, _ = _batcher(min_interval=3600.0, max_per_minute=1)
    a = batcher._throttle_due("Matrix/!r1:x", 1000.0)
    b = batcher._throttle_due("Matrix/!r2:x", 1000.0)
    assert a == 1000.0 and b == 1000.0  # 不同聊天互不拖累
    batcher._mark_decided("Matrix/!r1:x")
    a2 = batcher._throttle_due("Matrix/!r1:x", time.monotonic())
    b2 = batcher._throttle_due("Matrix/!r2:x", time.monotonic())
    assert a2 > time.monotonic() + 3500.0
    assert b2 <= time.monotonic()


def test_freeze_holds_and_thaw_releases() -> None:
    batcher, _ = _batcher()
    submitted: list[InboundMessage] = []
    batcher._submit_fn = lambda m: submitted.append(m)
    batcher.start()
    batcher.freeze()
    batcher.enqueue(_msg("held", event_id="e1"), chat_key="Matrix/!r1:x", probability=0.0)
    time.sleep(0.2)
    assert submitted == []
    batcher.thaw()
    deadline = time.monotonic() + 2.0
    while not submitted and time.monotonic() < deadline:
        time.sleep(0.01)
    batcher.stop()
    assert [m.text for m in submitted] == ["held"]


def test_inbound_deliver_decision_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    """decision_batch 未触发消息进待判队列，不直接调 chat.submit。"""
    from aris.platforms import decision as decision_mod

    reset_batcher()
    submitted: list[InboundMessage] = []
    flushed: list[list[InboundMessage]] = []
    controlled = DecisionBatcher(
        decision_mod.get_batcher().config,
        decide_fn=lambda state, job: (False, False),
        submit_fn=lambda m: submitted.append(m),
        flush_fn=lambda cid, stale: (flushed.append(list(stale)), len(stale))[1],
    )
    monkeypatch.setattr(decision_mod, "_default_batcher", controlled)

    with bus_chat_submit.override(
        lambda m: (submitted.append(m), SimpleNamespace(accepted=True))[1]
    ):
        account = SimpleNamespace(
            id="main",
            type="matrix",
            cid="cid1",
            name="主账号",
            whitelist=SimpleNamespace(enabled=False, allow_users=[], allow_rooms=[]),
            gate_defaults=SimpleNamespace(
                private="always", group="decision_batch", probability=0.0
            ),
        )
        config = SimpleNamespace(accounts=[], chats=[], allow_mention=True, allow_quote=True)
        book = AliasBook()
        inbound = Inbound(
            account="main",
            chat=SimpleNamespace(
                account="main", chat_id="!r1:x", chat_type="group", display_name="摸鱼群"
            ),
            sender="@bob:x",
            sender_name="小明",
            event_id="e1",
            text="今天天气不错",
            is_mention=False,
            is_reply_to_bot=False,
            occurred_at=datetime.datetime(2027, 1, 1, 12, 0, 0, tzinfo=datetime.UTC),
        )
        result = deliver(inbound=inbound, account=account, config=config, book=book)
        assert result["reason"] == "decision_pending"
        assert submitted == []
        assert [m.text for m in controlled._snapshot("Matrix/!r1:x")] == ["今天天气不错"]
    controlled.stop()
    reset_batcher()
