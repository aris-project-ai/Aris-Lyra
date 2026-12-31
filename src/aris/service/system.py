"""契约模块（路径自动派生）。"""

from __future__ import annotations

from aris.core.bus import event, service


@service
def restart() -> None:
    """优雅收尾后 execv 原地替换（总线服务 `system.restart` 的实现）。"""
    raise NotImplementedError


@event
def freeze(reason: str) -> None:
    """备份等冻结屏障开始前发布（订阅者自行移出热路径）。"""
    raise NotImplementedError


@event
def thaw(reason: str) -> None:
    """冻结屏障结束后发布。"""
    raise NotImplementedError


__all__ = [
    "freeze",
    "restart",
    "thaw",
]
