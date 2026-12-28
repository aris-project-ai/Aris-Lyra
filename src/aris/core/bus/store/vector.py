"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject, JsonValue

from aris.core.bus import service


@service
def count(table: str, **options: JsonValue) -> int:
    """总线服务：统计行数（options 见 store.vector.count，如 where/params）。"""
    raise NotImplementedError


@service
def dimension(table: str, column: str = "embedding") -> int | None:
    """总线服务：读某表向量列维度（换维度 = 重建表 + 重摄入，见 C1 定案）。"""
    raise NotImplementedError


@service
def ensure_index(table: str, column: str = "embedding", **options: JsonValue) -> str:
    """总线服务：建 HNSW 索引（幂等），返回索引名。"""
    raise NotImplementedError


@service
def search(table: str, query: list[float], **options: JsonValue) -> list[JsonObject]:
    """总线服务：向量近邻检索（参数见 store.vector.search）。"""
    raise NotImplementedError


@service
def upsert(table: str, rows: list[JsonObject], **options: JsonValue) -> int:
    """总线服务：按主键 upsert（序列字段按 vector 处理），返回影响行数。"""
    raise NotImplementedError


__all__ = [
    "count",
    "dimension",
    "ensure_index",
    "search",
    "upsert",
]
