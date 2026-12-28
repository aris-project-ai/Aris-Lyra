"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def list(cid: str, *, limit: int = 30, before: object = None) -> JsonObject:
    """`chat.sessions.list`：某角色的会话列表（最后活跃倒序，keyset 分页）。"""
    raise NotImplementedError


__all__ = [
    "list",
]
