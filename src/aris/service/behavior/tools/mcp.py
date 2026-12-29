"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.tools import ToolSpec

from aris.core.bus import service


@service
def ai_tools() -> list[ToolSpec]:
    """总线服务：agent 工具声明（`.ai_tools` 契约；触发连接触发冷启动）。"""
    raise NotImplementedError


__all__ = [
    "ai_tools",
]
