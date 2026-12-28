"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def conversations(cid: str) -> list[JsonObject]:
    """`memory.timeline.conversations`:确保最新后返回该角色的大会话段。"""
    raise NotImplementedError


@service
def recompute(cid: str) -> JsonObject:
    """`memory.timeline.recompute`:强制全量重算(CLI / 运维用)。"""
    raise NotImplementedError


__all__ = [
    "conversations",
    "recompute",
]
