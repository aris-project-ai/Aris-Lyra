"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.audit import AuditRecord

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def recent(limit: int | None = None) -> list[AuditRecord]:
    """查询最近流水（limit 缺省用配置值）。"""
    raise NotImplementedError


@service
def summary() -> JsonObject:
    """查询聚合统计。"""
    raise NotImplementedError


__all__ = [
    "recent",
    "summary",
]
