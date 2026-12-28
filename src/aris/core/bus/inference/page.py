"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def overview() -> JsonObject:
    """总线服务 `inference.page.overview`：页面一次性要的全部数据（只读）。"""
    raise NotImplementedError


__all__ = [
    "overview",
]
