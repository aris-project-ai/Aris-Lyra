"""契约模块（路径自动派生）。"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, TypedDict

from aris.core.bus import service

if TYPE_CHECKING:
    from aris.core.inbound import InboundMessage
    from aris.service.types import JsonObject

type HistoryCursor = tuple[datetime.datetime, str, int]


class HistoryMessage(TypedDict, total=False):
    """一条历史消息（read 带 ref，session / recent 带 tools）。"""

    session_id: str
    seq: int
    kind: str
    speaker: str
    sender_label: str
    source: JsonObject
    content: str
    occurred_at: datetime.datetime
    covers_upto_seq: int | None
    ref: str
    tools: list[JsonObject]


class HistoryReadPage(TypedDict):
    messages: list[HistoryMessage]
    next: HistoryCursor | None


class RecentMessagesPage(TypedDict):
    messages: list[HistoryMessage]
    next: HistoryCursor | None


class SessionMessagesPage(TypedDict):
    messages: list[HistoryMessage]
    next: int | None


class ChatSessionSummary(TypedDict):
    session_id: str
    sources: list[str]
    started_at: datetime.datetime
    last_active: datetime.datetime
    turn_count: int
    status: str
    message_count: int


class SessionListPage(TypedDict):
    sessions: list[ChatSessionSummary]
    next: datetime.datetime | None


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
) -> HistoryReadPage:
    """`chat.history.read`：分页读某个角色的历史原文（只读，无副作用）。"""
    raise NotImplementedError


@service
def recent(
    cid: str,
    *,
    since: datetime.datetime | None = None,
    until: datetime.datetime | None = None,
    before: HistoryCursor | None = None,
    limit: int = 50,
    include_tools: bool = False,
    kinds: tuple[str, ...] = ("user", "assistant", "compact"),
) -> RecentMessagesPage:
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
) -> SessionMessagesPage:
    """`chat.history.session`：小会话消息（按 seq 倒序取一页，返回时正序）。"""
    raise NotImplementedError


@service
def flush_buffered(cid: str, messages: list[InboundMessage]) -> int:
    """命中冲刷落库：把决策环形缓冲的旧消息写进当前会话历史，返回写入条数。

    只随判「说」/ 触发命中调用（§4.4 / §8.9），event_id 按当前会话去重；
    经该 cid 管线串行执行，不与正常轮次并行改历史。
    """
    raise NotImplementedError


__all__ = [
    "ChatSessionSummary",
    "HistoryCursor",
    "HistoryMessage",
    "HistoryReadPage",
    "RecentMessagesPage",
    "SessionListPage",
    "SessionMessagesPage",
    "flush_buffered",
    "latest",
    "read",
    "recent",
    "session",
]
