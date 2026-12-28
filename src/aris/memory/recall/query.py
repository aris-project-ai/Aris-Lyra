"""检索查询向量:经 `store.embed` 取一次;失败返回 None。

向量只是检索的一条通路:模型不可用 / 维度拿不到时降级到关键词,
绝不阻断 `memory_search`(MEMORY.md §7.1)。
"""

from __future__ import annotations

from loguru import logger

from aris.core.bus.store.embed import run as bus_store_embed_run


def embed_query(text: str) -> list[float] | None:
    """把查询文本变成向量;空文本或任何失败都返回 None。"""
    if not text or not text.strip():
        return None
    try:
        if not bus_store_embed_run.bound:
            return None
        vectors = bus_store_embed_run([text]) or []
        if not vectors:
            return None
        return [float(value) for value in vectors[0]]
    except Exception as exc:  # noqa: BLE001 —— 向量不可用只降级
        logger.debug(f"查询向量生成失败,降级关键词:{type(exc).__name__}: {exc}")
        return None


__all__ = ["embed_query"]
