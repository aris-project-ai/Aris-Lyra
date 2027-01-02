"""平台 decision_batch 攒批决策（§4.4 / §8.9 / §4.12）。

只在白名单 + 去重之后记录每聊天的**内存环形缓冲**（只 user 正文，带 sender_label；
工具调用 / 结果 / 思考链一律不进；重启即丢），并以此为判定输入：
state = 人设（prompt.md）+ 环形缓冲逐字消息 + 本批标记（结构化对象）。

判「说」/ 触发命中 → 缓冲里未落库的旧消息经 chat.history.flush_buffered 一次性写入历史，
再 chat.submit；判「不说」→ 只滚缓冲、进节流等待；降级 → 概率掷骰。
节流按**平台聊天**（per-chat，与环形缓冲同键）各算 min_interval / max_per_minute。
"""

from __future__ import annotations

import heapq
import itertools
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from aris.core.connection.decision.conf import DecisionConfig, DecisionMode, get_decision_config
from aris.core.connection.decision.gate import decide_bool, gate_question
from aris.core.connection.llm.config import load_providers
from aris.core.inbound import InboundMessage
from aris.infra import paths
from aris.service.chat import submit as bus_chat_submit
from aris.service.chat.history import flush_buffered as bus_chat_history_flush_buffered
from aris.service.system import freeze as bus_system_freeze
from aris.service.system import thaw as bus_system_thaw


@dataclass
class _BufEntry:
    message: InboundMessage
    flushed: bool = False


class DecisionBuffer:
    """每聊天环形缓冲（最近 history_size 条 user 正文，内存、重启即丢）。"""

    def __init__(self, size: int) -> None:
        self._size = max(1, size)
        self._entries: list[_BufEntry] = []
        self._event_ids: set[str] = set()

    def feed(self, message: InboundMessage) -> None:
        """白名单 + 去重之后喂入；只收 user 正文，含已唤醒消息。"""
        if not message.text.strip():
            return
        if message.event_id and message.event_id in self._event_ids:
            return
        self._entries.append(_BufEntry(message))
        if message.event_id:
            self._event_ids.add(message.event_id)
        while len(self._entries) > self._size:
            dropped = self._entries.pop(0)
            if dropped.message.event_id:
                self._event_ids.discard(dropped.message.event_id)

    def snapshot(self) -> list[InboundMessage]:
        """判定输入：最近逐字消息（只读）。"""
        return [e.message for e in self._entries]

    def take_unflushed(self) -> list[InboundMessage]:
        """命中冲刷：取出未落库条目并标记已冲刷（chat 侧再按 event_id 兜底去重）。"""
        out: list[InboundMessage] = []
        for entry in self._entries:
            if not entry.flushed:
                entry.flushed = True
                out.append(entry.message)
        return out


@dataclass(order=True)
class _Job:
    due: float
    seq: int
    chat_key: str = field(compare=False)
    cid: str = field(compare=False)
    messages: list[InboundMessage] = field(compare=False)
    probability: float = field(compare=False)
    chat_label: str = field(compare=False)


class DecisionBatcher:
    """进程级决策攒批与调度（单 worker；pending / 节流 / 冻结全内存）。"""

    def __init__(
        self,
        config: DecisionConfig | None = None,
        *,
        decide_fn: Any = None,
        submit_fn: Any = None,
        flush_fn: Any = None,
    ) -> None:
        self.config = config or get_decision_config()
        self._decide_fn = decide_fn  # 测试注入；None = 走真门控
        self._submit_fn = submit_fn or bus_chat_submit
        self._flush_fn = flush_fn or bus_chat_history_flush_buffered
        self._lock = threading.Lock()
        self._buffers: dict[str, DecisionBuffer] = {}
        self._pending: dict[str, list[InboundMessage]] = {}
        self._probabilities: dict[str, float] = {}
        self._timers: dict[str, threading.Timer] = {}
        self._decision_times: dict[str, list[float]] = {}
        self._heap: list[_Job] = []
        self._seq = itertools.count(1)
        self._wake = threading.Event()
        self._frozen = threading.Event()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None

    # ---- 入站入口 ----

    def feed(self, message: InboundMessage, *, chat_key: str) -> None:
        """白名单 + 平台去重之后调用：先喂缓冲（含已唤醒消息）。"""
        with self._lock:
            buf = self._buffers.setdefault(chat_key, DecisionBuffer(self.config.history_size))
            buf.feed(message)

    def enqueue(
        self,
        message: InboundMessage,
        *,
        chat_key: str,
        probability: float,
        chat_label: str = "",
    ) -> None:
        """未触发消息进该聊天的待判队列：静默 batch_window / 满 batch_max 先到先判。"""
        self.start()
        with self._lock:
            self._probabilities[chat_key] = probability
            pending = self._pending.setdefault(chat_key, [])
            pending.append(message)
            timer = self._timers.pop(chat_key, None)
            if timer is not None:
                timer.cancel()
            if len(pending) >= max(1, self.config.batch_max):
                self._pop_pending(chat_key)
            else:
                t = threading.Timer(
                    max(0.05, self.config.batch_window), self._on_window, args=(chat_key,)
                )
                t.daemon = True
                self._timers[chat_key] = t
                t.start()

    def flush_and_submit(self, cid: str, chat_key: str, messages: list[InboundMessage]) -> None:
        """触发命中 / 判「说」：先冲刷缓冲旧消息落库，再提交命中批次。"""
        with self._lock:
            buf = self._buffers.get(chat_key)
            stale = buf.take_unflushed() if buf else []
        self._flush(cid, stale)
        for message in messages:
            self._submit_fn(message)

    def _flush(self, cid: str, stale: list[InboundMessage]) -> None:
        if stale:
            try:
                self._flush_fn(cid, stale)
            except Exception as exc:  # noqa: BLE001 —— 冲刷失败不阻断命中回复
                logger.warning(f"冲刷落库失败（cid={cid}）：{type(exc).__name__}: {exc}")

    # ---- 窗口与节流 ----

    def _on_window(self, chat_key: str) -> None:
        with self._lock:
            self._timers.pop(chat_key, None)
            if self._pending.get(chat_key):
                self._pop_pending(chat_key)

    def _pop_pending(self, chat_key: str) -> None:
        """从待判队列取整批并按 per-chat 节流计算 due（调用方持锁）。"""
        timer = self._timers.pop(chat_key, None)
        if timer is not None:
            timer.cancel()
        group = self._pending.pop(chat_key, [])
        if not group:
            return
        now = time.monotonic()
        due = self._throttle_due(chat_key, now)
        first = group[0]
        heapq.heappush(
            self._heap,
            _Job(
                due=due,
                seq=next(self._seq),
                chat_key=chat_key,
                cid=first.cid,
                messages=group,
                probability=self._probabilities.pop(chat_key, 0.0),
                chat_label=first.chat_label,
            ),
        )
        self._wake.set()

    def _throttle_due(self, chat_key: str, now: float) -> float:
        """per-chat 节流：min_interval + 每分钟 max_per_minute，返回最早可判时间。"""
        times = [ts for ts in self._decision_times.get(chat_key, []) if now - ts < 60.0]
        self._decision_times[chat_key] = times
        due = now
        if times:
            if len(times) >= max(1, self.config.max_per_minute):
                due = max(due, times[0] + 60.0)
            due = max(due, times[-1] + max(0.0, self.config.min_interval))
        return due

    def _mark_decided(self, chat_key: str) -> None:
        now = time.monotonic()
        times = [ts for ts in self._decision_times.get(chat_key, []) if now - ts < 60.0]
        times.append(now)
        self._decision_times[chat_key] = times

    # ---- worker ----

    def start(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._stop.clear()
            self._worker = threading.Thread(
                target=self._run, name="platform-decision-batcher", daemon=True
            )
            self._worker.start()

    def freeze(self) -> None:
        """system.freeze：暂停判定与冲刷写库（不丢 pending）。"""
        self._frozen.set()
        for timer in list(self._timers.values()):
            timer.cancel()
        with self._lock:
            self._timers.clear()
            for chat_key in list(self._pending):
                if self._pending[chat_key]:
                    self._pop_pending(chat_key)
            self._wake.set()

    def thaw(self) -> None:
        """system.thaw：恢复判定；已过期的 job 立即判（漏跑只补最近一次的精神）。"""
        self._frozen.clear()
        self._wake.set()

    def stop(self) -> None:
        """platforms.stop 调用：停 timer 与 worker，幂等。"""
        self._stop.set()
        self._wake.set()
        for timer in list(self._timers.values()):
            timer.cancel()
        with self._lock:
            self._timers.clear()
        worker = self._worker
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=5.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._frozen.is_set():
                self._wake.wait(timeout=0.5)
                self._wake.clear()
                continue
            with self._lock:
                wait = None if not self._heap else max(0.0, self._heap[0].due - time.monotonic())
            if wait is None:
                self._wake.wait(timeout=0.5)
                self._wake.clear()
                continue
            if wait > 0:
                self._wake.wait(timeout=min(wait, 0.5))
                self._wake.clear()
                continue
            with self._lock:
                if not self._heap or self._heap[0].due > time.monotonic():
                    continue
                job = heapq.heappop(self._heap)
            try:
                self._judge(job)
            except Exception as exc:  # noqa: BLE001 —— 单条判定失败不拖垮 worker
                logger.error(f"决策判定异常（chat={job.chat_key}）：{type(exc).__name__}: {exc}")

    def _judge(self, job: _Job) -> None:
        self._mark_decided(job.chat_key)
        config = self.config
        if config.mode != DecisionMode.DEDICATED or not config.model:
            self._fallback(job)
            return
        state = build_state(
            config, job.cid, job.chat_label, self._snapshot(job.chat_key), job.messages
        )
        if self._decide_fn is not None:
            allowed, degraded = self._decide_fn(state, job)
        else:
            from aris.infra.settings import get_settings

            providers = load_providers(get_settings().llm_providers_file)
            verdict = decide_bool(providers, config, state=state, question=gate_question(config))
            allowed, degraded = verdict.allowed, verdict.degraded
        if degraded:
            self._fallback(job)
        elif allowed:
            self.flush_and_submit(job.cid, job.chat_key, job.messages)
        else:
            logger.debug(f"决策判「不说」（chat={job.chat_key}，{len(job.messages)} 条）")

    def _snapshot(self, chat_key: str) -> list[InboundMessage]:
        with self._lock:
            buf = self._buffers.get(chat_key)
            return buf.snapshot() if buf else []

    def _fallback(self, job: _Job) -> None:
        """降级到概率回复（§4.12 硬原则：不以存在决策模型为前提）。"""
        if random.random() < job.probability:
            self.flush_and_submit(job.cid, job.chat_key, job.messages)
        else:
            logger.debug(f"决策降级且概率未命中（chat={job.chat_key}，p={job.probability}）")


# --------------------------------------------------------------------------- 工具


def build_state(
    config: DecisionConfig,
    cid: str,
    chat_label: str,
    buffer_messages: list[InboundMessage],
    batch: list[InboundMessage],
) -> dict[str, Any]:
    """组装结构化决策 state：人设 + 最近逐字消息（只 user 正文）+ 本批标记。"""
    from contextlib import suppress

    persona = ""
    prompt_path = paths.characters_dir() / cid / "prompt.md"
    with suppress(OSError):
        persona = prompt_path.read_text(encoding="utf-8")
    if config.persona_max_chars > 0 and len(persona) > config.persona_max_chars:
        persona = persona[: config.persona_max_chars]
    batch_ids = {m.event_id for m in batch if m.event_id}
    return {
        "persona": persona,
        "chat": {"label": chat_label},
        "messages": [
            {
                "sender": m.sender_label,
                "text": m.text,
                "in_batch": bool(m.event_id and m.event_id in batch_ids),
            }
            for m in buffer_messages
        ],
    }


_default_batcher: DecisionBatcher | None = None
_batcher_lock = threading.Lock()


def get_batcher() -> DecisionBatcher:
    """进程级单例攒批器（模块内持有，serve 收尾调 stop_batcher）。"""
    global _default_batcher
    with _batcher_lock:
        if _default_batcher is None:
            _default_batcher = DecisionBatcher()
        return _default_batcher


def stop_batcher() -> None:
    """platforms.stop 调用；测试隔离用 reset_batcher。"""
    global _default_batcher
    with _batcher_lock:
        if _default_batcher is not None:
            _default_batcher.stop()
            _default_batcher = None


def reset_batcher() -> None:
    """测试隔离用。"""
    stop_batcher()


def subscribe_freeze() -> None:
    """订阅冻结屏障（MMCB §6；重复订阅由总线去重）。"""
    bus_system_freeze.subscribe(lambda reason: get_batcher().freeze())
    bus_system_thaw.subscribe(lambda reason: get_batcher().thaw())


__all__ = [
    "DecisionBatcher",
    "DecisionBuffer",
    "build_state",
    "get_batcher",
    "reset_batcher",
    "stop_batcher",
    "subscribe_freeze",
]
