"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def fallback_context(cid: str, query: str) -> str:
    """兜底检索文本(空串 = 不注入)。只注入不写库。"""
    raise NotImplementedError


@service
def identity_tips(cid: str) -> list[str]:
    raise NotImplementedError


@service
def inject_context(
    cid: str,
    *,
    library_id: str | None = None,
    speaker_entity_id: str | None = None,
    now: datetime | None = None,
) -> str:
    raise NotImplementedError


@service
def library_for(cid: str) -> str | None:
    raise NotImplementedError


@service
def library_location(library_id: str) -> JsonObject:
    raise NotImplementedError


@service
def owner_label() -> str:
    """归属人称谓（`memory.toml [inject] owner_label`，默认「主人」）。"""
    raise NotImplementedError


@service
def pending_recall(cid: str) -> str:
    """取出并清掉待注入的回忆(只注入一次)。"""
    raise NotImplementedError


@service
def start() -> str:
    raise NotImplementedError


@service
def status() -> JsonObject:
    raise NotImplementedError


__all__ = [
    "fallback_context",
    "identity_tips",
    "inject_context",
    "library_for",
    "library_location",
    "owner_label",
    "pending_recall",
    "start",
    "status",
]
