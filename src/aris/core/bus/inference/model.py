"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def load(
    model_id: str, *, artifact_id: str | None = None, mode: str = "on_demand", forced: bool = False
) -> JsonObject:
    """总线服务 `inference.model.load`：加载本地模型（幂等，预算不足报 device.oom）。"""
    raise NotImplementedError


@service
def unload(model_id: str) -> bool:
    """总线服务 `inference.model.unload`：卸载本地模型。"""
    raise NotImplementedError


__all__ = [
    "load",
    "unload",
]
