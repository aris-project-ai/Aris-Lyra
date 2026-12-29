"""契约模块（路径自动派生）。"""

from __future__ import annotations

from aris.core.bus import service


@service
def pending() -> list[str]:
    """总线服务：列出待执行迁移 id。"""
    raise NotImplementedError


@service
def run() -> list[str]:
    """总线服务：应用全部待执行迁移，返回本次应用的 id。"""
    raise NotImplementedError


__all__ = [
    "pending",
    "run",
]
