"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import datetime

    from aris.chat.history import HistoryCursor

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def latest(cid: str) -> str | None:
    """该角色最新一条真实对话消息的 ref（`<session_id>:<seq>`）。"""
    raise NotImplementedError


@service
def read(
    cid: str,
    *,
    session_id: str | None = None,
    since: datetime.datetime | None = None,
    until: datetime.datetime | None = None,
    kinds: tuple[str, ...] = ("user", "assistant"),
    after: HistoryCursor | None = None,
    limit: int = 200,
    include_content: bool = True,
) -> JsonObject:
    """`chat.history.read`：分页读某个角色的历史原文（只读，无副作用）。"""
    raise NotImplementedError


@service
def recent(
    cid: str,
    *,
    since: object = None,
    until: object = None,
    before: tuple | None = None,
    limit: int = 50,
    include_tools: bool = False,
    kinds: tuple[str, ...] = ("user", "assistant", "compact"),
) -> JsonObject:
    """`chat.history.recent`：大会话视图的跨会话消息（时间正序返回，默认停在段尾）。"""
    raise NotImplementedError


@service
def session(
    cid: str,
    session_id: str,
    *,
    before_seq: int | None = None,
    limit: int = 50,
    include_tools: bool = True,
    kinds: tuple[str, ...] = ("user", "assistant", "compact"),
) -> JsonObject:
    """`chat.history.session`：小会话消息（按 seq 倒序取一页，返回时正序）。"""
    raise NotImplementedError


__all__ = [
    "latest",
    "read",
    "recent",
    "session",
]
