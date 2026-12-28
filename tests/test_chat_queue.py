"""T5/T6：入站管线测试（攒批三路径 / 背压 / 控制项 / chat.submit 契约）。"""

from __future__ import annotations

import threading

import pytest

from aris.chat import submit as submit_mod
from aris.chat.conf import ChatConfig
from aris.chat.queue import (
    CONTROL_ITEMS,
    ControlItem,
    InboundMessage,
    InboundPipeline,
    PipelineClosed,
    drain_all,
    get_pipeline,
    reset_registry,
)


def make_config(**overrides: object) -> ChatConfig:
    config = ChatConfig()
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


def make_message(
    cid: str = "c1", *, text: str = "你好", chat_id: str = "room1", **kw: object
) -> InboundMessage:
    return InboundMessage(
        cid=cid,
        platform="matrix",
        account_id="a1",
        chat_id=chat_id,
        chat_type="group",
        chat_label="摸鱼群",
        sender_id="u1",
        sender_label="小明",
        event_id="evt-" + text + str(len(text)),
        text=text,
        **kw,
    )


class Recorder:
    """批次 / 控制项执行记录器（可阻塞模拟长轮次）。"""

    def __init__(self) -> None:
        self.batches: list = []
        self.controls: list = []
        self.block = threading.Event()
        self.entered = threading.Event()

    def run_batch(self, batch: object) -> None:
        self.entered.set()
        self.batches.append(batch)  # 先记录再阻塞，避免与断言竞争
        self.block.wait(timeout=5)

    def run_control(self, item: object) -> None:
        self.entered.set()
        self.controls.append(item)  # 先记录再阻塞
        self.block.wait(timeout=5)

    def release(self) -> None:
        self.block.set()


@pytest.fixture()
def clean_registry() -> None:
    reset_registry()
    yield
    submit_mod._reset_for_tests()


def test_idle_immediate_dispatch(clean_registry: None) -> None:
    """路径 1：空闲且缓冲空 → 立即封批发车（单条一批，零等待）。"""
    recorder = Recorder()
    pipeline = InboundPipeline(
        "c1",
        config=make_config(batch_window=5.0),
        batch_executor=recorder.run_batch,
        control_executor=recorder.run_control,
    )
    pipeline.submit(make_message(text="a"))
    assert recorder.entered.wait(timeout=2)
    recorder.release()
    assert len(recorder.batches) == 1
    assert [m.text for m in recorder.batches[0].messages] == ["a"]


def test_busy_buffer_queues_and_window_seals(clean_registry: None) -> None:
    """路径 2 / 3：执行中进缓冲，窗口封批；轮末先清已封批。"""
    recorder = Recorder()
    pipeline = InboundPipeline(
        "c1",
        config=make_config(batch_window=0.1),
        batch_executor=recorder.run_batch,
        control_executor=recorder.run_control,
    )
    pipeline.submit(make_message(text="m1"))
    assert recorder.entered.wait(timeout=2)  # 第一批执行中
    pipeline.submit(make_message(text="m2"))  # 进缓冲，挂 0.1s 窗口
    threading.Event().wait(0.2)  # 等窗口封批
    recorder.release()
    threading.Event().wait(2)  # 等第二批执行完
    assert len(recorder.batches) == 2
    assert [m.text for m in recorder.batches[1].messages] == ["m2"]


def test_dense_messages_merge(clean_registry: None) -> None:
    """密集消息合并：burst 的第 2 条起并入同一缓冲，封成一批。"""
    recorder = Recorder()
    pipeline = InboundPipeline(
        "c1",
        config=make_config(batch_window=0.1),
        batch_executor=recorder.run_batch,
        control_executor=recorder.run_control,
    )
    pipeline.submit(make_message(text="m1"))
    assert recorder.entered.wait(timeout=2)
    pipeline.submit(make_message(text="m2"))
    pipeline.submit(make_message(text="m3"))
    threading.Event().wait(0.25)  # 等窗口把 m2/m3 合并封批
    recorder.release()
    threading.Event().wait(2)
    assert len(recorder.batches) == 2
    assert [m.text for m in recorder.batches[1].messages] == ["m2", "m3"]


def test_max_messages_seals_early(clean_registry: None) -> None:
    """攒满 batch_max_messages 立即封批（不等窗口）。"""
    recorder = Recorder()
    pipeline = InboundPipeline(
        "c1",
        config=make_config(batch_window=30.0, batch_max_messages=2),
        batch_executor=recorder.run_batch,
        control_executor=recorder.run_control,
    )
    pipeline.submit(make_message(text="m1"))
    assert recorder.entered.wait(timeout=2)
    pipeline.submit(make_message(text="m2"))
    pipeline.submit(make_message(text="m3"))  # 缓冲满 2 条 → 立即封批
    recorder.release()
    threading.Event().wait(2)
    assert len(recorder.batches) == 2
    assert [m.text for m in recorder.batches[1].messages] == ["m2", "m3"]


def test_backpressure_drops_oldest(clean_registry: None) -> None:
    """背压：缓冲超上限丢最旧、留预览，封批合成溢出系统块；审计只记条数。"""
    recorder = Recorder()
    audits: list[tuple] = []
    pipeline = InboundPipeline(
        "c1",
        config=make_config(batch_window=30.0, queue_max_messages=3, batch_max_messages=0),
        batch_executor=recorder.run_batch,
        control_executor=recorder.run_control,
        audit=lambda target, detail: audits.append((target, detail)),
    )
    pipeline.submit(make_message(text="m1"))
    assert recorder.entered.wait(timeout=2)
    for text in ("m2", "m3", "m4", "m5"):
        pipeline.submit(make_message(text=text))
    # 缓冲上限 3：m5 进入时 total=4 → 丢最旧的 m2
    pipeline.submit_control(ControlItem(cid="c1", name="new-s", depth="full"))  # 冲刷封批
    recorder.release()
    threading.Event().wait(2)
    assert any(a[0] == "chat.queue.overflow" and a[1].get("dropped") == 1 for a in audits)
    overflow_batches = [b for b in recorder.batches if b.overflow]
    assert overflow_batches, "应有批次带溢出预览"
    block = overflow_batches[0].overflow_block()
    assert block is not None and "你错过了 1 条" in block and "m2" in block


def test_control_flushes_and_orders(clean_registry: None) -> None:
    """控制项：先冲刷待生成批次（立即封批），再排在自己后面；顺序 = 发送顺序。"""
    recorder = Recorder()
    pipeline = InboundPipeline(
        "c1",
        config=make_config(batch_window=30.0),
        batch_executor=recorder.run_batch,
        control_executor=recorder.run_control,
    )
    pipeline.submit(make_message(text="m1"))
    assert recorder.entered.wait(timeout=2)
    pipeline.submit(make_message(text="m2"))  # 进缓冲（窗口 30s 不会自己封）
    pipeline.submit_control(ControlItem(cid="c1", name="new-s", depth="full"))
    recorder.release()
    threading.Event().wait(2)
    assert len(recorder.batches) == 2  # m2 被冲刷成一批
    assert len(recorder.controls) == 1


def test_closed_pipeline_rejects(clean_registry: None) -> None:
    pipeline = InboundPipeline(
        "c1",
        config=make_config(),
        batch_executor=lambda b: None,
        control_executor=lambda i: None,
    )
    pipeline.close()
    with pytest.raises(PipelineClosed):
        pipeline.submit(make_message())
    with pytest.raises(PipelineClosed):
        pipeline.submit_control(ControlItem(cid="c1", name="new-s"))


def test_registry_same_cid_same_pipeline(clean_registry: None) -> None:
    first = get_pipeline(
        "c1",
        batch_executor=lambda b: None,
        control_executor=lambda i: None,
        config=make_config(),
    )
    second = get_pipeline(
        "c1",
        batch_executor=lambda b: None,
        control_executor=lambda i: None,
        config=make_config(),
    )
    assert first is second
    drain_all()
    with pytest.raises(PipelineClosed):
        first.submit(make_message())


# ---------- chat.submit 契约（依赖总线服务，用替身隔离） ----------


class _FakeService:
    """总线契约替身：带 .bound 且可调用。"""

    def __init__(self, result: object = None, *, bound: bool = True) -> None:
        self.bound = bound
        self._result = result

    def __call__(self, *args: object, **kwargs: object) -> object:
        return self._result


@pytest.fixture()
def fake_bus(monkeypatch: pytest.MonkeyPatch) -> None:
    """替身：store.ready=True、loop.run 已绑定；隔离真实总线状态。"""
    monkeypatch.setattr(submit_mod, "bus_behavior_loop_run", _FakeService())
    monkeypatch.setattr(submit_mod, "bus_store_ready", _FakeService(True))
    monkeypatch.setattr(submit_mod, "active_session_id", lambda cid: None)


def test_submit_rejects_blank_cid(fake_bus: None, clean_registry: None) -> None:
    result = submit_mod.submit(make_message(cid="  "))
    assert (result.accepted, result.reason) == (False, "unknown_cid")


def test_submit_rejects_llm_missing(
    fake_bus: None,
    clean_registry: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(submit_mod, "bus_behavior_loop_run", _FakeService(bound=False))
    result = submit_mod.submit(make_message())
    assert (result.accepted, result.reason) == (False, "llm_unavailable")


def test_submit_rejects_store_unavailable(
    fake_bus: None,
    clean_registry: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(submit_mod, "bus_store_ready", _FakeService(False))  # store.ready → False
    result = submit_mod.submit(make_message())
    assert (result.accepted, result.reason) == (False, "store_unavailable")


def test_submit_rejects_session_stale(
    fake_bus: None,
    clean_registry: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(submit_mod, "active_session_id", lambda cid: "real-session")
    result = submit_mod.submit(make_message(session_id="old-session"))
    assert (result.accepted, result.reason) == (False, "session_stale")


def test_submit_rejects_when_disabled(
    fake_bus: None,
    clean_registry: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder()
    get_pipeline(
        "c1",
        batch_executor=recorder.run_batch,
        control_executor=recorder.run_control,
        config=make_config(),
    )
    drain_all()
    result = submit_mod.submit(make_message())
    assert (result.accepted, result.reason) == (False, "disabled")


def test_submit_accepts_and_dispatches(
    fake_bus: None,
    clean_registry: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder()
    monkeypatch.setattr(submit_mod, "_batch_executor", recorder.run_batch)
    monkeypatch.setattr(submit_mod, "_control_executor", recorder.run_control)
    result = submit_mod.submit(make_message(text="hello"))
    assert result.accepted and result.batch_id
    assert recorder.entered.wait(timeout=2)
    recorder.release()
    assert [m.text for m in recorder.batches[0].messages] == ["hello"]


def test_submit_queue_full_protective_branch(
    fake_bus: None,
    clean_registry: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(message: object) -> str:
        raise RuntimeError("饱和保护")

    monkeypatch.setattr(submit_mod, "_batch_executor", lambda b: None)
    monkeypatch.setattr(submit_mod, "_control_executor", lambda i: None)
    pipeline = get_pipeline(
        "c1",
        batch_executor=lambda b: None,
        control_executor=lambda i: None,
        config=make_config(),
    )
    monkeypatch.setattr(pipeline, "submit", broken)
    result = submit_mod.submit(make_message())
    assert (result.accepted, result.reason) == (False, "queue_full")


def test_control_items_contract() -> None:
    """控制项深度口径（§8.4 / §8.4a）：new-s 完整；new / model 空壳。"""
    assert CONTROL_ITEMS == {"new-s": "full", "new": "shell", "model": "shell"}
