"""chat 入站管线：缓冲 / 攒批 / 背压 / 控制项（§4.4、§8.9 定稿）。

每个 `cid` 一条管线（InboundPipeline），三条路径：
1. 空闲且该来源缓冲空 → 消息到达**立即封批发车**（零等待）；
2. 轮次执行中 → 进缓冲（不打断不丢），窗口在执行期间并行计时，封批后 FIFO 排队；
3. 轮次结束、缓冲非空 → 已封批的立即处理，未封批的继续等窗口。

控制项（会改会话状态的 /# 命令）与普通消息进**同一 cid 串行队列**：先冲刷全部待生成
批次（立即封批），再排在自己后面独立执行；命令不进历史。背压：待处理缓冲超
`queue_max_messages` → 丢最旧、留预览（封批时合成溢出系统块）；不拒新消息、不阻塞平台。

批次 / 控制项执行器由调用方注入（S6 无生产者；S9 / S11 接线真实现）。全部线程 daemon。
"""

from __future__ import annotations

import itertools
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from loguru import logger

from .conf import ChatConfig, get_chat_config
from .interrupt import InterruptController

# 控制项：会改会话状态的 /# 命令（§4.4「命令与控制项」）；S6 执行深度见 §8.4 / §8.4a
CONTROL_ITEMS: dict[str, str] = {"new-s": "full", "new": "shell", "model": "shell"}

OVERFLOW_TAG = "[系统·排队溢出]"

# S10.6 lazy：PG 首次启动期间挂住全部管线的执行闸门；默认开启（既有语义不变）
_startup_gate = threading.Event()
_startup_gate.set()


class PipelineClosed(RuntimeError):
    """入站管线已关闭（chat.drain 之后），不再接受新消息。"""


# InboundMessage 载荷契约在 core/inbound.py（platforms 也要产出，中立层）——re-export 保兼容
from aris.core.inbound import InboundMessage  # noqa: E402


@dataclass
class MessageBatch:
    """封批产物：一批消息按发送顺序组成一次请求边界（§4.4「批次与消息条目」）。"""

    batch_id: str
    cid: str
    source_key: str
    messages: list[InboundMessage]
    overflow: list[str] = field(default_factory=list)  # 被丢消息的预览

    def overflow_block(self) -> str | None:
        """溢出系统块（无溢出返回 None）。"""
        if not self.overflow:
            return None
        return (
            OVERFLOW_TAG
            + " 你错过了 "
            + str(len(self.overflow))
            + " 条："
            + "；".join(self.overflow)
        )


@dataclass
class ControlItem:
    """控制项：先冲刷待生成批次、独立执行、不进历史。"""

    cid: str
    name: str  # new-s / new / model
    arg: str = ""
    depth: str = "full"  # full = 完整实现；shell = 识别 + 未就绪提示（S6 口径）


@dataclass
class FlushItem:
    """决策环形缓冲命中冲刷：与批次 / 控制项同队列串行写历史（§4.4 / §8.9）。"""

    cid: str
    messages: list[InboundMessage]
    done: threading.Event = field(default_factory=threading.Event)
    written: int = 0
    error: str = ""

    def wait_for_result(self) -> int:
        """等冲刷执行完，返回写入条数；失败记日志并返回 0（不阻断主流程）。"""
        self.done.wait()
        return self.written


class InboundPipeline:
    """单 cid 的入站管线（缓冲 / 攒批 / 背压 / 串行执行）。线程安全；调用方持锁约定见 _pump。"""

    def __init__(
        self,
        cid: str,
        *,
        config: ChatConfig,
        batch_executor: Callable[[MessageBatch], None],
        control_executor: Callable[[ControlItem], None],
        flush_executor: Callable[[FlushItem], int] | None = None,
        audit: Callable[[str, dict], None] | None = None,
    ) -> None:
        self.cid = cid
        self._config = config
        self._batch_executor = batch_executor
        self._control_executor = control_executor
        self._flush_executor = flush_executor
        self._audit = audit
        self._lock = threading.Lock()
        self._buffers: dict[str, list[InboundMessage]] = {}
        self._pending_ids: dict[str, str] = {}
        self._timers: dict[str, threading.Timer] = {}
        self._entries: deque[MessageBatch | ControlItem | FlushItem] = deque()
        self._overflow: deque[str] = deque(maxlen=config.queue_overflow_max_entries)
        self._dropped_since_seal = 0
        self._executing = False
        self._executing_entry: MessageBatch | ControlItem | FlushItem | None = None
        self._interrupt = InterruptController(
            enabled=config.interrupt_enabled, max_per_turn=config.interrupt_max_per_turn
        )
        self._closed = False
        self._batch_ids = itertools.count(1)
        self._gate = _startup_gate

    # ---- 入口（submit 调用；同步只入队、立即返回） ----

    def submit(self, message: InboundMessage) -> str:
        """入队一条消息，返回其所属批次的 batch_id。调用方持锁之外。"""
        with self._lock:
            if self._closed:
                raise PipelineClosed("入站管线已关闭")
            key = message.source_key(self._config.buffer_scope)
            buffer = self._buffers.setdefault(key, [])
            if key not in self._pending_ids:
                self._pending_ids[key] = "b-" + str(next(self._batch_ids))
            buffer.append(message)
            self._enforce_backpressure()  # 新消息计入总量后再判溢出（丢最旧，不拒新消息）
            batch_id = self._pending_ids[key]
            self._seal_or_wait(key)
            self._pump()
            return batch_id

    def submit_control(self, item: ControlItem) -> None:
        """控制项入队：先冲刷全部待生成批次（立即封批），再排在自己后面。"""
        with self._lock:
            if self._closed:
                raise PipelineClosed("入站管线已关闭")
            for key in list(self._buffers):
                self._seal(key)
            self._entries.append(item)
            self._pump()

    def submit_flush(self, messages: list[InboundMessage]) -> FlushItem:
        """冲刷落库入队：排在已封批条目之后按 FIFO 执行，调用方等 FlushItem.done。"""
        item = FlushItem(cid=self.cid, messages=list(messages))
        with self._lock:
            if self._closed:
                item.error = "pipeline_closed"
                item.done.set()
                return item
            self._entries.append(item)
            self._pump()
        return item

    def close(self) -> None:
        """关闭管线（停定时器、拒新消息）；chat.drain 用。已封批条目留在队列。"""
        with self._lock:
            self._closed = True
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()

    def wake(self) -> None:
        """闸门打开后唤醒本管线（持锁调 _pump）。"""
        with self._lock:
            self._pump()

    def fail_gate(self, on_failed: Callable[[MessageBatch | ControlItem], None]) -> None:
        """启动失败：关闭管线并把待执行条目交给错误回执回调，避免静默丢失。"""
        with self._lock:
            self._closed = True
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()
            for key in list(self._buffers):
                if self._buffers[key]:
                    self._seal(key)
            entries = list(self._entries)
            self._entries.clear()
        for entry in entries:
            if isinstance(entry, FlushItem):
                entry.error = "startup_failed"
                entry.done.set()
            else:
                on_failed(entry)

    # ---- 攒批状态机（§8.9 定稿三路径） ----

    def _seal_or_wait(self, key: str) -> None:
        """路径 1 / 2 的封批判定：立即发车、上限封批，或挂窗口定时器。"""
        buffer = self._buffers.get(key, [])
        immediate = not self._executing and len(buffer) == 1
        over_messages = (
            self._config.batch_max_messages > 0 and len(buffer) >= self._config.batch_max_messages
        )
        over_tokens = (
            self._config.batch_max_tokens > 0
            and sum(m.token_estimate() for m in buffer) >= self._config.batch_max_tokens
        )
        if immediate or over_messages or over_tokens:
            self._seal(key)
            return
        self._ensure_timer(key)

    def _ensure_timer(self, key: str) -> None:
        """（重）挂静默封批定时器：每来一条重新计时。"""
        existing = self._timers.get(key)
        if existing is not None:
            existing.cancel()
        timer = threading.Timer(self._config.batch_window, self._seal_from_timer, args=(key,))
        timer.daemon = True
        self._timers[key] = timer
        timer.start()

    def _seal_from_timer(self, key: str) -> None:
        """窗口到点：静默期满封批并分发（Timer 线程）。"""
        with self._lock:
            self._timers.pop(key, None)
            if self._closed or not self._buffers.get(key):
                return
            self._seal(key)
            self._pump()

    def _seal(self, key: str) -> MessageBatch:
        """把缓冲封成批次入队（消费累积的溢出预览）；调用方持锁。"""
        timer = self._timers.pop(key, None)
        if timer is not None:
            timer.cancel()
        messages = self._buffers.pop(key, [])
        self._pending_ids.pop(key, None)
        overflow = list(self._overflow)
        self._overflow.clear()
        batch = MessageBatch(
            batch_id="b-" + str(next(self._batch_ids)),
            cid=self.cid,
            source_key=key,
            messages=messages,
            overflow=overflow,
        )
        self._entries.append(batch)
        # 批间打断（S11.2.5）：批次执行中来了新封批 → 请求打断当前轮；decision_batch 聊天
        # 天然晚于决策判「说」（判「说」的消息才进管线封批），无需额外分支。
        if self._executing and isinstance(self._executing_entry, MessageBatch):
            verdict = self._interrupt.request()
            if verdict == "request":
                logger.info(f"批间打断（cid={self.cid}）：批次 {batch.batch_id} 到达，打断当前轮")
        return batch

    def requeue(self, messages: list[InboundMessage]) -> None:
        """打断后旧批剩余条目回队（已过门控）：整段追加为新批次，FIFO 排在既有条目之后。"""
        if not messages:
            return
        with self._lock:
            if self._closed:
                return
            batch = MessageBatch(
                batch_id="b-" + str(next(self._batch_ids)),
                cid=self.cid,
                source_key=messages[0].source_key(self._config.buffer_scope),
                messages=list(messages),
                overflow=[],
            )
            self._entries.append(batch)

    # ---- 背压（T6） ----

    def _enforce_backpressure(self) -> None:
        """待处理缓冲总量超 queue_max_messages → 丢最旧、留预览；不拒新消息。"""
        cap = self._config.queue_max_messages
        if cap <= 0:
            return
        total = sum(len(b) for b in self._buffers.values())
        if total <= cap:
            return
        dropped = 0
        while total > cap and any(self._buffers.values()):
            oldest_key = min(
                (k for k in self._buffers if self._buffers[k]),
                key=lambda k: self._buffers[k][0].occurred_at,
            )
            dropped_msg = self._buffers[oldest_key].pop(0)
            self._overflow.append(dropped_msg.preview(self._config.queue_overflow_preview_len))
            self._dropped_since_seal += 1
            dropped += 1
            total -= 1
        if dropped:
            # 只记条数，不记正文（§4.4）
            logger.warning(f"入站缓冲溢出（cid={self.cid}）：丢弃 {dropped} 条最旧消息，仅保留预览")
            if self._audit is not None:
                self._audit("chat.queue.overflow", {"dropped": dropped})

    # ---- 串行分发 ----

    def _pump(self) -> None:
        """空闲且有序列条目时起 worker 执行一条；调用方持锁。"""
        if self._executing or self._closed or not self._gate.is_set() or not self._entries:
            return
        entry = self._entries.popleft()
        self._executing = True
        thread = threading.Thread(
            target=self._run_entry, args=(entry,), name="chat-pipeline-" + self.cid, daemon=True
        )
        thread.start()

    @property
    def interrupt(self) -> InterruptController:
        """本管线的批间打断控制器（执行器经 get_pipeline 取用）。"""
        return self._interrupt

    def _run_entry(self, entry: MessageBatch | ControlItem | FlushItem) -> None:
        """执行一条序列条目（worker 线程）；异常记 error 不拖垮管线。"""
        with self._lock:
            self._executing_entry = entry
        try:
            if isinstance(entry, ControlItem):
                self._control_executor(entry)
            elif isinstance(entry, FlushItem):
                if self._flush_executor is None:
                    entry.error = "flush_executor_missing"
                    logger.warning(f"冲刷条目无执行器（cid={self.cid}），已跳过")
                else:
                    written = self._flush_executor(entry)
                    entry.written = written or 0
            else:
                self._batch_executor(entry)
        except Exception as exc:  # noqa: BLE001 —— 执行器异常不拖垮管线
            logger.error(f"管线执行异常（cid={self.cid}）：{type(exc).__name__}: {exc}")
            if isinstance(entry, FlushItem):
                entry.error = str(exc)
        finally:
            if isinstance(entry, FlushItem):
                entry.done.set()
            with self._lock:
                self._executing = False
                self._executing_entry = None
                self._pump()  # 轮末：先清已封批；未封批的继续等窗口（路径 3）


# ---- 进程级管线注册表（每 cid 一条） ----

_pipelines: dict[str, InboundPipeline] = {}
_registry_lock = threading.Lock()


def get_pipeline(
    cid: str,
    *,
    batch_executor: Callable[[MessageBatch], None],
    control_executor: Callable[[ControlItem], None],
    flush_executor: Callable[[FlushItem], int] | None = None,
    config: ChatConfig | None = None,
    audit: Callable[[str, dict], None] | None = None,
) -> InboundPipeline:
    """取（或建）该 cid 的管线。"""
    with _registry_lock:
        pipeline = _pipelines.get(cid)
        if pipeline is None:
            pipeline = InboundPipeline(
                cid,
                config=config or get_chat_config(),
                batch_executor=batch_executor,
                control_executor=control_executor,
                flush_executor=flush_executor,
                audit=audit,
            )
            _pipelines[cid] = pipeline
        return pipeline


def drain_all() -> None:
    """chat.drain：停定时器并关闭全部管线（优雅停机；已封批条目留在队列）。"""
    with _registry_lock:
        for pipeline in _pipelines.values():
            pipeline.close()


def reset_registry() -> None:
    """清空注册表并打开启动闸门（测试隔离用）。"""
    with _registry_lock:
        _pipelines.clear()
    set_startup_gate(True)


def startup_gate() -> threading.Event:
    """进程级启动闸门（S10.6 lazy）。"""
    return _startup_gate


def set_startup_gate(open_: bool) -> None:
    """开 / 关启动闸门。"""
    if open_:
        _startup_gate.set()
    else:
        _startup_gate.clear()


def wake_all_pipelines() -> None:
    """闸门打开后唤醒全部管线。"""
    with _registry_lock:
        pipelines = list(_pipelines.values())
    for pipeline in pipelines:
        pipeline.wake()


def fail_all_pipelines(on_failed: Callable[[MessageBatch | ControlItem], None]) -> None:
    """启动失败时清空全部管线的待执行条目并回执。"""
    with _registry_lock:
        pipelines = list(_pipelines.values())
    for pipeline in pipelines:
        pipeline.fail_gate(on_failed)
