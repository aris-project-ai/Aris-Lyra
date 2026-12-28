"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def importance(library_id: str, cid: str, who: str, value: int) -> JsonObject:
    """改人物重要度（0~100）。"""
    raise NotImplementedError


@service
def impression(library_id: str, cid: str, who: str, text: str) -> JsonObject:
    """改自由段印象（≤150 字，超限拒绝不截断）。"""
    raise NotImplementedError


@service
def list(
    library_id: str, cid: str, *, with_card_only: bool = True, query: str = ""
) -> builtins.list[JsonObject]:
    """人物卡列表（默认只有卡的实体，按重要度降序）。"""
    raise NotImplementedError


@service
def merge(library_id: str, cid: str, canonical: str, others: builtins.list[str]) -> JsonObject:
    """把 others 合并进 canonical（身份 / 事实 / 事件关联改绑）。"""
    raise NotImplementedError


@service
def owner(library_id: str, cid: str, who: str | None) -> JsonObject:
    """设 / 取消归属人（同一 cid 旧归属先清，再设新的）。"""
    raise NotImplementedError


@service
def pin(library_id: str, cid: str, who: str, pinned: bool = True) -> JsonObject:
    """固定 / 取消固定一张人物卡。"""
    raise NotImplementedError


@service
def rename(library_id: str, cid: str, who: str, name: str) -> JsonObject:
    """给实体改名（旧名进别名，避免匹配断掉）。"""
    raise NotImplementedError


__all__ = [
    "importance",
    "impression",
    "list",
    "merge",
    "owner",
    "pin",
    "rename",
]
