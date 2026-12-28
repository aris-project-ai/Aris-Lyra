"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def add(payload: JsonObject) -> JsonObject:
    """新建用户引擎（只支持 Tavily 兼容 api / mcp）。"""
    raise NotImplementedError


@service
def delete(engine_id: str) -> JsonObject:
    """删除一个引擎（内置 Bing 不可删）。"""
    raise NotImplementedError


@service
def list() -> builtins.list[JsonObject]:
    """列出注册表条目 + 可用性（供搜索顺序页渲染）。"""
    raise NotImplementedError


@service
def reorder(order: builtins.list[str]) -> JsonObject:
    """按给定 id 顺序重写注册表（必须覆盖全部条目，不允许未知项）。"""
    raise NotImplementedError


@service
def toggle(engine_id: str) -> JsonObject:
    """切换一个引擎的启用态（Bing 也允许禁用；auto 不落盘不在此列）。"""
    raise NotImplementedError


__all__ = [
    "add",
    "delete",
    "list",
    "reorder",
    "toggle",
]
