"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def dimension() -> int:
    """总线服务：当前 embedding 的向量维度（建表前要先问它）。"""
    raise NotImplementedError


@service
def preload() -> JsonObject:
    """总线服务：后台预热 embedding（委托 inference；S5b 起它是真实现方）。"""
    raise NotImplementedError


@service
def run(texts: list[str]) -> list[list[float]]:
    """总线服务：文本 → 向量（门面，S5b 起转调 `inference.embed`）。"""
    raise NotImplementedError


@service
def status() -> JsonObject:
    """总线服务：embedding 预热状态（不触发加载）。"""
    raise NotImplementedError


__all__ = [
    "dimension",
    "preload",
    "run",
    "status",
]
