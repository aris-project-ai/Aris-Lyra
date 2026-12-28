"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def apply(pid: str, selected: list[str]) -> None:
    """应用 fetch 结果：勾选候选写回 providers.toml + 更新缺失记录。"""
    raise NotImplementedError


@service
def plan(pid: str) -> JsonObject:
    """执行 fetch 审核全流程，返回可展示的同步计划摘要。"""
    raise NotImplementedError


__all__ = [
    "apply",
    "plan",
]
