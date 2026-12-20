"""一次维护运行的作用域状态(事件抽取 / 两周记共用)。

## 为什么是模块级当前值

维护工具(`memory_write_events` 等)在 agent loop 里被调用,而工具函数拿不到
「这次抽取的缓冲区和后端是哪一份」的参数——工具 schema 只有模型填的字段。
可选做法:

1. 经 `ToolContext` 传:要向 `core` 的通用上下文塞记忆专属字段,污染跨模块契约;
2. 模块级当前运行 + 上下文管理器:工具函数直接读「当前是谁在跑」。

这里选 2。安全性依据是契约本身:**Aris 单进程、记忆维护在 chat 串行队列里、不加锁**
(`MEMORY.md` §8)。同一时刻只会有一次维护运行,所以不需要锁。
不用 `contextvars` 是因为工具执行可能落在工作线程(并行工具调用),
`contextvars` 不跨线程,模块级变量才是真的进程内可见。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from loguru import logger

from ..backends.base import MemoryBackend


@dataclass
class MaintenanceRun:
    """一次维护运行的缓冲与上限。

    事件的可见(实体 / 事实)写入在**循环完整结束后**由主进程统一提交;
    中途失败整个缓冲丢弃(`MEMORY.md` §8 / §9.1)。
    """

    cid: str
    backend: MemoryBackend
    max_events: int = 60
    session_id: str | None = None
    buffer: list[dict[str, Any]] = field(default_factory=list)
    discarded: int = 0
    # 两周记:只读工具的时间范围与写工具收集到的正文(多次调用 = 最后一次覆盖)
    window_from: datetime | None = None
    window_to: datetime | None = None
    journal_text: str | None = None
    journal_calls: int = 0

    def write_journal(self, content: str) -> None:
        """收下两周记正文;多次调用只留最后一次(契约:完全覆盖,不追加)。"""
        self.journal_text = content
        self.journal_calls += 1

    def add_events(self, events: list[dict[str, Any]]) -> int:
        """把一批事件收进缓冲,返回真正收下的条数。

        超过上限的条数**丢弃并计数**,不截断半条、不覆盖已有条目:
        大窗口保护(`MEMORY.md` §9.1)要求优先保留先写的重要事件。
        """
        accepted = 0
        for event in events:
            if len(self.buffer) >= self.max_events:
                self.discarded += 1
                continue
            self.buffer.append(event)
            accepted += 1
        if self.discarded:
            logger.warning(
                f"事件抽取超出上限 {self.max_events} 条:本次丢弃 {self.discarded} 条"
                f"(cid={self.cid})"
            )
        return accepted


_CURRENT: MaintenanceRun | None = None


@contextmanager
def activate(run: MaintenanceRun) -> Iterator[MaintenanceRun]:
    """把 `run` 设为当前维护运行;退出时恢复上一层(支持嵌套测试)。"""
    global _CURRENT
    previous = _CURRENT
    _CURRENT = run
    try:
        yield run
    finally:
        _CURRENT = previous


def current() -> MaintenanceRun | None:
    """当前维护运行(不在维护调用里返回 None)。"""
    return _CURRENT


def require() -> MaintenanceRun:
    """取当前维护运行;不在维护调用里就报错(工具只在该上下文可用)。"""
    run = _CURRENT
    if run is None:
        raise RuntimeError("维护工具只能在维护调用(事件抽取 / 两周记)里使用")
    return run


__all__ = ["MaintenanceRun", "activate", "current", "require"]
