"""S11.2.5 批间打断：控制器状态机、封批请求点、剩余条目回队与执行器归属判定。"""

from __future__ import annotations

import threading

import pytest

from aris.chat import submit as chat_submit
from aris.chat.conf import ChatConfig
from aris.chat.interrupt import InterruptController, reset_interrupts
from aris.chat.queue import (
    ControlItem,
    InboundMessage,
    InboundPipeline,
    MessageBatch,
    get_pipeline,
    reset_registry,
)


@pytest.fixture(autouse=True)
def _clean_registry() -> None:
    """隔离管线 / 控制器注册表与 submit 模块状态。"""
    reset_registry()
    reset_interrupts()
    yield
    reset_registry()
    reset_interrupts()
    chat_submit._reset_for_tests()


def _msg(text: str, cid: str = "cid-it") -> InboundMessage:
    return InboundMessage(
        cid=cid,
        platform="matrix",
        account_id="acc",
        chat_id="!room",
        chat_type="group",
        chat_label="测试群",
        sender_id="@u",
        sender_label="用户",
        event_id=text,
        text=text,
    )


# ------------------------------------------------------------------ 控制器状态机


def test_controller_request_states() -> None:
    """quiet → request → duplicate；计数耗尽 → limit；关闭 → disabled。"""
    ctl = InterruptController(enabled=True, max_per_turn=1)
    assert ctl.request() == "quiet"  # 尚无输出，不允许打断
    ctl.mark_output()
    assert ctl.request() == "request"
    assert ctl.request() == "duplicate"  # 幂等，不重复消耗
    ctl.clear()
    assert ctl.request() == "limit"  # 计数已耗尽

    off = InterruptController(enabled=False, max_per_turn=3)
    assert off.request() == "disabled"


def test_controller_start_turn_resets_and_preserves_pending() -> None:
    """start_turn 重置产出与计数；窗口期已收到的打断请求顺延到本轮。"""
    ctl = InterruptController(enabled=True, max_per_turn=3)
    ctl.mark_output()
    assert ctl.request() == "request"
    ctl.start_turn()
    assert ctl.stop_requested()  # pending 保留
    assert ctl.request() == "duplicate"
    ctl.clear()
    ctl.start_turn()
    assert not ctl.stop_requested()  # 无 pending 则清零
    assert ctl.request() == "quiet"  # 产出标记已重置


# ------------------------------------------------------------------ 封批请求点（_seal）


def _pipeline(cid: str = "cid-it", **overrides: object) -> InboundPipeline:
    config = ChatConfig(batch_window=5.0, **overrides)  # type: ignore[arg-type]
    return InboundPipeline(
        cid,
        config=config,
        batch_executor=lambda batch: None,
        control_executor=lambda item: None,
    )


def test_seal_requests_interrupt_during_batch() -> None:
    """批次执行中封批 → 请求打断；控制项执行中 / 未产出 → 不打断。"""
    p = _pipeline()
    m1, m2 = _msg("第一条"), _msg("第二条")
    current = MessageBatch(batch_id="b-cur", cid=p.cid, source_key="k", messages=[m1])
    with p._lock:
        p._executing = True
        p._executing_entry = current
        p.interrupt.mark_output()
        p._buffers["k"] = [m2]
        p._seal("k")
    assert p.interrupt.stop_requested()

    p2 = _pipeline("cid-it2")
    with p2._lock:
        p2._executing = True
        p2._executing_entry = ControlItem(cid=p2.cid, name="new-s")
        p2.interrupt.mark_output()
        p2._buffers["k"] = [_msg("第三条")]
        p2._seal("k")
    assert not p2.interrupt.stop_requested()  # 控制项不产生 LLM 轮，不打断

    p3 = _pipeline("cid-it3")
    with p3._lock:
        p3._executing = True
        p3._executing_entry = MessageBatch(
            batch_id="b-cur", cid=p3.cid, source_key="k", messages=[m1]
        )
        p3._buffers["k"] = [_msg("第四条")]
        p3._seal("k")
    assert not p3.interrupt.stop_requested()  # 本轮尚无输出（quiet），不打断


def test_seal_respects_disabled() -> None:
    """interrupt_enabled=false：执行中封批也不打断（回到 §8.9 排队行为）。"""
    p = _pipeline("cid-off", interrupt_enabled=False)
    with p._lock:
        p._executing = True
        p._executing_entry = MessageBatch(
            batch_id="b-cur", cid=p.cid, source_key="k", messages=[_msg("第一条")]
        )
        p.interrupt.mark_output()
        p._buffers["k"] = [_msg("第二条")]
        p._seal("k")
    assert not p.interrupt.stop_requested()


# ------------------------------------------------------------------ 剩余条目回队


def test_requeue_appends_batch() -> None:
    """requeue 整段追加为新批次（FIFO 在既有条目之后）；空段与关闭态为空操作。"""
    p = _pipeline()
    m2, m3 = _msg("第二条"), _msg("第三条")
    p.requeue([])
    p.requeue([m2, m3])
    with p._lock:
        assert len(p._entries) == 1
        entry = p._entries[0]
        assert isinstance(entry, MessageBatch)
        assert [m.text for m in entry.messages] == ["第二条", "第三条"]


# ------------------------------------------------------------------ 执行器接线


class _FakeSession:
    """替身 session.ask：可控产出增量与打断注入（模拟 loop 的 should_stop 轮询）。"""

    def __init__(self, pipeline: InboundPipeline, interrupt_on: set[str]) -> None:
        self.pipeline = pipeline
        self.interrupt_on = interrupt_on
        self.calls: list[str] = []

    def ask(self, text: str, should_stop=None, **kwargs: object):
        self.calls.append(text)
        yield "你好"
        if text in self.interrupt_on:
            # 模拟 _seal 在本条输出期间封批并请求打断（执行器已 mark_output）
            assert self.pipeline.interrupt.request() == "request"
        if should_stop is not None and should_stop():
            return  # 模拟 loop INTERRUPTED（真实 ask 会回滚未完成轮）
        yield "！"


def test_executor_interrupted_mid_turn_requeues_remainder(monkeypatch: pytest.MonkeyPatch) -> None:
    """本条输出中被打断：本条（已回滚）与其后剩余条目整段回队。"""
    m1, m2, m3 = _msg("一"), _msg("二"), _msg("三")
    p = get_pipeline(
        "cid-ex1",
        config=ChatConfig(),
        batch_executor=chat_submit._default_batch_executor,
        control_executor=lambda item: None,
    )
    fake = _FakeSession(p, {m2.text})
    monkeypatch.setattr(chat_submit, "_session_for", lambda cid: fake)
    chat_submit._default_batch_executor(
        MessageBatch(batch_id="b-1", cid=p.cid, source_key="k", messages=[m1, m2, m3])
    )
    assert fake.calls == ["一", "二"]  # 三未执行
    with p._lock:
        assert len(p._entries) == 1
        entry = p._entries[0]
        assert isinstance(entry, MessageBatch)
        assert [m.text for m in entry.messages] == ["二", "三"]  # 已回滚的「二」也回队
    assert not p.interrupt.stop_requested()  # 处理完已清除，不误伤后续批次


def test_executor_interrupt_after_completion_requeues_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    """打断请求落在本条完成之后：本条不回队，只回队其后剩余条目。"""
    m1, m2 = _msg("一"), _msg("二")
    p = get_pipeline(
        "cid-ex2",
        config=ChatConfig(),
        batch_executor=chat_submit._default_batch_executor,
        control_executor=lambda item: None,
    )

    class _LateSession(_FakeSession):
        """末条完成后才收到打断请求（stop_seen=False 的归属分支）。"""

        def ask(self, text: str, should_stop=None, **kwargs: object):
            self.calls.append(text)
            yield "你好"
            yield "！"
            if text in self.interrupt_on:
                self.pipeline.interrupt.request()

    fake = _LateSession(p, {m2.text})
    monkeypatch.setattr(chat_submit, "_session_for", lambda cid: fake)
    chat_submit._default_batch_executor(
        MessageBatch(batch_id="b-1", cid=p.cid, source_key="k", messages=[m1, m2])
    )
    assert fake.calls == ["一", "二"]
    with p._lock:
        assert not p._entries  # 末条已完成，无剩余可回队
    assert not p.interrupt.stop_requested()


def test_executor_no_output_not_interrupted(monkeypatch: pytest.MonkeyPatch) -> None:
    """本轮尚无输出（quiet）：封批请求点返回 quiet，不打断、两条都完整执行。"""

    class _SilentSession(_FakeSession):
        """不产出任何增量即结束（模拟工具阶段 / 无输出轮）。"""

        def ask(self, text: str, should_stop=None, **kwargs: object):
            self.calls.append(text)
            if text in self.interrupt_on:
                # 模拟 _seal 请求打断：本轮尚无输出 → quiet
                assert self.pipeline.interrupt.request() == "quiet"
            return iter(())  # 无产出即结束（非生成器，直接给空迭代）

    m1, m2 = _msg("一"), _msg("二")
    p = get_pipeline(
        "cid-ex3",
        config=ChatConfig(),
        batch_executor=chat_submit._default_batch_executor,
        control_executor=lambda item: None,
    )
    fake = _SilentSession(p, {m1.text})
    monkeypatch.setattr(chat_submit, "_session_for", lambda cid: fake)
    chat_submit._default_batch_executor(
        MessageBatch(batch_id="b-1", cid=p.cid, source_key="k", messages=[m1, m2])
    )
    assert fake.calls == ["一", "二"]  # 两条都完整执行，无回队
    with p._lock:
        assert not p._entries


def test_thread_safety_request_from_seal_thread() -> None:
    """request 与 start_turn 并发不崩（锁覆盖状态机）。"""
    ctl = InterruptController(enabled=True, max_per_turn=3)
    errors: list[Exception] = []

    def _worker() -> None:
        try:
            for _ in range(200):
                ctl.mark_output()
                ctl.request()
                ctl.clear()
                ctl.start_turn()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert not errors
