"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def get(library_id: str, cid: str, entry_id: str) -> JsonObject | None:
    """取一条条目的全文与来源。"""
    raise NotImplementedError


@service
def list(
    library_id: str,
    cid: str,
    *,
    kind: str = "",
    preset: str = "",
    visibility: str = "",
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int | None = 50,
) -> builtins.list[JsonObject]:
    """按条件列条目（时间倒序；`w_eff` 由显示层惰性计算）。"""
    raise NotImplementedError


@service
def patch(
    library_id: str,
    cid: str,
    entry_id: str,
    action: str,
    *,
    weight: int | None = None,
    visibility: str | None = None,
) -> JsonObject:
    """单条目操作：set-weight / mark-important / pin / unpin / visibility / purge。"""
    raise NotImplementedError


@service
def recall(library_id: str, cid: str, *, limit: int = 2) -> builtins.list[JsonObject]:
    """加权随机想起几条（只读，不写库）。"""
    raise NotImplementedError


@service
def search(
    library_id: str, cid: str, query: str, *, scope: str = "refined", limit: int = 10
) -> builtins.list[JsonObject]:
    """检索（refined = 事件/总结，raw = 原文块）；结果不改权重、不写命中。"""
    raise NotImplementedError


@service
def stats(library_id: str, cid: str) -> JsonObject:
    """统计（`MEMORY.md` §15 四项）：kind/preset 分布、w_eff、近 7 天新增、命中分布。"""
    raise NotImplementedError


__all__ = [
    "get",
    "list",
    "patch",
    "recall",
    "search",
    "stats",
]
