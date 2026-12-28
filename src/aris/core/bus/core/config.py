"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def items() -> list[JsonObject]:
    """总线服务 `config.items`：全部配置项的扁平列表（给设置页 / CLI）。"""
    raise NotImplementedError


__all__ = [
    "items",
]
