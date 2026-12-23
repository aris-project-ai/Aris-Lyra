"""一次维护运行的作用域状态(事件抽取 / 两周记共用)。

## 为什么是模块级、但按 cid 分键

维护工具(`memory_write_events` 等)在 agent loop 里被调用,工具 schema 只有模型
填的字段;工具函数要知道「这次抽取的缓冲区和后端是哪一份」,只能从运行上下文取。

- 多角色同时运行后,**每个角色有自己的串行队列**,不同 cid 的维护可以同时进行
  (`MEMORY.md` §8 的「串行」是同一 cid 内,不是全进程);
- 所以当前运行不能是一个单值,而是 `cid → MaintenanceRun`;同一 cid 内仍由队列
  保证只有一个,不同 cid 互不影响;
- 工具通过 `ToolContext.cid` 取自己那一份,不靠「全局只有一个」。

不用 `contextvars` 是因为工具执行可能落在工作线程(并行工具调用),
`contextvars` 不跨线程,模块级字典才是真的进程内可见。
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


_CURRENT: dict[str, MaintenanceRun] = {}


@contextmanager
def activate(run: MaintenanceRun) -> Iterator[MaintenanceRun]:
    """把 `run` 设为该 cid 的当前维护运行;退出时恢复该 cid 的上一层(支持嵌套)。"""
    previous = _CURRENT.get(run.cid)
    _CURRENT[run.cid] = run
    try:
        yield run
    finally:
        if previous is None:
            _CURRENT.pop(run.cid, None)
        else:
            _CURRENT[run.cid] = previous


def current(cid: str | None = None) -> MaintenanceRun | None:
    """取当前维护运行。

    - 给了 `cid`:只返回该角色的运行(多角色并行时唯一正确的用法);
    - 没给:`cid` 省略只在恰好一个运行时返回它(兼容测试与单角色路径);
      同时有多个运行则返回 None,不猜。
    """
    if cid is not None:
        return _CURRENT.get(cid)
    if len(_CURRENT) == 1:
        return next(iter(_CURRENT.values()))
    return None


def require(cid: str | None = None) -> MaintenanceRun:
    """取当前维护运行;不在维护调用里(或 cid 不明)就报错。"""
    run = current(cid)
    if run is None:
        raise RuntimeError("维护工具只能在维护调用(事件抽取 / 两周记)里使用,且需带 cid")
    return run


__all__ = ["MaintenanceRun", "activate", "current", "require"]
