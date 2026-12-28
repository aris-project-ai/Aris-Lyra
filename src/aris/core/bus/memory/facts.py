"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject, JsonValue

from aris.core.bus import service


@service
def remove(library_id: str, cid: str, fact_id: str) -> JsonObject:
    """撤回一条事实（标 superseded，保留历史）。"""
    raise NotImplementedError


@service
def update(library_id: str, cid: str, fact_id: str, **changes: JsonValue) -> JsonObject:
    """更正一条事实（新行 active + 旧行 superseded）。"""
    raise NotImplementedError


__all__ = [
    "remove",
    "update",
]
