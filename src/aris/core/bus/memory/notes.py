"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def delete(cid: str, note_id: str) -> JsonObject:
    raise NotImplementedError


@service
def list(cid: str, query: str = "") -> builtins.list[JsonObject]:
    """笔记列表（空 query = 按更新时间列最近；有 query = LIKE 子串）。"""
    raise NotImplementedError


@service
def read(cid: str, note_id: str) -> JsonObject | None:
    raise NotImplementedError


@service
def write(cid: str, content: str, note_id: str | None = None) -> JsonObject:
    raise NotImplementedError


__all__ = [
    "delete",
    "list",
    "read",
    "write",
]
