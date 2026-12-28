"""契约模块（路径自动派生）。"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from aris.core.bus import service

if TYPE_CHECKING:
    from aris.core.bus.chat.history import SessionListPage


@service
def list(cid: str, *, limit: int = 30, before: datetime.datetime | None = None) -> SessionListPage:
    """`chat.sessions.list`：某角色的会话列表（最后活跃倒序，keyset 分页）。"""
    raise NotImplementedError


__all__ = [
    "list",
]
