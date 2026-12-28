"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from aris.core.bus import service

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject


class TimelineConversation(TypedDict):
    """一条大会话段（时间轴聚类结果）。"""

    conversation_id: str
    started_at: str
    ended_at: str
    message_count: int
    computed_at: str | None


@service
def conversations(cid: str) -> list[TimelineConversation]:
    """`memory.timeline.conversations`:确保最新后返回该角色的大会话段。"""
    raise NotImplementedError


@service
def recompute(cid: str) -> JsonObject:
    """`memory.timeline.recompute`:强制全量重算(CLI / 运维用)。"""
    raise NotImplementedError


__all__ = [
    "TimelineConversation",
    "conversations",
    "recompute",
]
