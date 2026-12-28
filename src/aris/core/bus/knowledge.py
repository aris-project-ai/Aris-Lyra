"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from aris.core.bus import service

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject


class KnowledgeHit(TypedDict):
    """知识库检索命中。"""

    id: int
    source_path: str
    title: str
    heading_path: str
    chunk_index: int
    content: str
    distance: float


class KnowledgeSearchResponse(TypedDict):
    """`knowledge.search` 返回。"""

    query: str
    results: list[KnowledgeHit]
    enabled: bool


@service
def ingest(targets: list[str]) -> list[JsonObject]:
    raise NotImplementedError


@service
def reindex() -> str:
    raise NotImplementedError


@service
def remove(source_path: str) -> JsonObject:
    raise NotImplementedError


@service
def search(query: str, limit: int | None = None) -> KnowledgeSearchResponse:
    raise NotImplementedError


@service
def sources() -> list[JsonObject]:
    raise NotImplementedError


@service
def start() -> JsonObject:
    """总线服务：确保知识库 schema 与索引就绪（serve 启动步骤）。"""
    raise NotImplementedError


@service
def status() -> JsonObject:
    raise NotImplementedError


@service
def upload(items: list[JsonObject]) -> list[JsonObject]:
    raise NotImplementedError


__all__ = [
    "KnowledgeHit",
    "KnowledgeSearchResponse",
    "ingest",
    "reindex",
    "remove",
    "search",
    "sources",
    "start",
    "status",
    "upload",
]
