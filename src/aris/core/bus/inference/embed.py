"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from aris.core.bus import service

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject


class EmbeddingIdentity(TypedDict):
    """当前 embedding 模型身份（不加载模型即可得）。"""

    provider: str
    model: str
    revision: str
    dimension: int
    loaded: bool
    similarity_floor: float


@service
def dimension() -> int:
    """总线服务 `inference.embed.dimension`：不加载模型地给维度。"""
    raise NotImplementedError


@service
def identity() -> EmbeddingIdentity:
    """总线服务 `inference.embed.identity`：当前 embedding 模型身份（不加载模型）。"""
    raise NotImplementedError


@service
def preload() -> JsonObject:
    """总线服务 `inference.embed_preload`：后台预热，立即返回。"""
    raise NotImplementedError


@service
def run(texts: list[str]) -> list[list[float]]:
    """总线服务 `inference.embed`：文本 → 向量（经 worker）。"""
    raise NotImplementedError


@service
def status() -> JsonObject:
    """总线服务 `inference.embed_status`：预热状态（不触发加载）。"""
    raise NotImplementedError


__all__ = [
    "EmbeddingIdentity",
    "dimension",
    "identity",
    "preload",
    "run",
    "status",
]
