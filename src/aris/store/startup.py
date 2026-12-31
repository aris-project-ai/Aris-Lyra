"""S10.6 lazy 模式：PG 启动状态机与单飞锁。

仅在 `startup_mode = lazy` 且 serve 把 `store.db` 标为待用时启用；其余模式默认
处于 ready，不改变既有探活与连接语义。首次真正使用时由 `trigger()` 起一个后台线程
执行 `store._start`（首次可能联网下载数分钟），并发调用只触发一次。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from enum import StrEnum
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from ..service.types import JsonObject


class StartupState(StrEnum):
    """PG 启动生命周期：待用 / 启动中 / 就绪 / 失败。"""

    IDLE = "idle"
    STARTING = "starting"
    READY = "ready"
    FAILED = "failed"


class StartupGate:
    """单飞启动闸门：非阻塞触发，状态可查，失败可重试。"""

    def __init__(self, start_fn: Callable[[], object]) -> None:
        self._start_fn = start_fn
        self._lock = threading.Lock()
        self._enabled = False
        self._state = StartupState.READY
        self._reason = ""
        self._thread: threading.Thread | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def state(self) -> StartupState:
        """未启用 lazy 时恒为 ready（既有行为不变）。"""
        return self._state if self._enabled else StartupState.READY

    @property
    def reason(self) -> str:
        return self._reason if self._enabled else ""

    def enable_lazy(self) -> None:
        """进入 lazy 待用态（仅 serve 启动时调用）。"""
        with self._lock:
            self._enabled = True
            self._state = StartupState.IDLE
            self._reason = ""

    def disable(self) -> None:
        """退出 lazy 模式（测试隔离 / 非 lazy 启动）。"""
        with self._lock:
            self._enabled = False
            self._state = StartupState.READY
            self._reason = ""
            self._thread = None

    def as_dict(self) -> JsonObject:
        with self._lock:
            return {
                "enabled": self._enabled,
                "state": (self._state if self._enabled else StartupState.READY).value,
                "reason": self._reason if self._enabled else "",
            }

    def trigger(self) -> bool:
        """非阻塞触发后台启动；已在启动中或就绪时返回 False。"""
        with self._lock:
            if not self._enabled:
                return False
            if self._state in (StartupState.STARTING, StartupState.READY):
                return False
            self._state = StartupState.STARTING
            self._reason = ""
            thread = threading.Thread(target=self._run, name="aris-store-startup", daemon=True)
            self._thread = thread
        thread.start()
        return True

    def _run(self) -> None:
        try:
            self._start_fn()
        except Exception as exc:  # noqa: BLE001 —— 失败落状态供重试与回执
            with self._lock:
                self._state = StartupState.FAILED
                self._reason = str(exc)
            logger.error(f"lazy 启动 PostgreSQL 失败：{exc}")
        else:
            self.mark_ready()

    def mark_ready(self) -> None:
        with self._lock:
            if self._enabled:
                self._state = StartupState.READY
                self._reason = ""

    def mark_failed(self, reason: str) -> None:
        with self._lock:
            if self._enabled:
                self._state = StartupState.FAILED
                self._reason = reason


def _bootstrap_start() -> dict:
    """后台启动入口：复用 store._start 的幂等获取 / 自启 / 迁移路径。"""
    from . import _start

    return _start(autostart=True, init_if_missing=True)


gate = StartupGate(_bootstrap_start)


__all__ = ["StartupGate", "StartupState", "gate"]
