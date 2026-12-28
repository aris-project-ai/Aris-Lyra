"""语义块写入：把一段真实对话切块存进 `memory_chunks`。

`memory_chunks` 是 raw 检索的载体（`MEMORY.md` §10）：块自带正文，`source_ref`
只做溯源、不反查 chat。切块规则：

- 最小单位 = 一条消息，不切半条；
- **话轮不拆**：只在 `user` 消息之前切，assistant / tool 结果跟随它的 user；
- 条数（`chunks.max_messages`）或估算 token（`chunks.max_tokens`）到线是**信号**，
  触发后回退到最近的安全边界；
- 超长单条自己成块。

块 id 由 `(cid, 首条 ref, 末条 ref)` 决定：抽取重试时同一段块 id 不变，
后端 `insert_chunks` 遇到已存在的 id 直接跳过，不产生重复。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from aris.core.bus.inference.embed import identity as bus_inference_embed_identity
from aris.core.bus.store.embed import run as bus_store_embed_run

from .backends.base import ChunkRow, MemoryBackend
from .conf import get_memory_config

_ROLE_TURN_START = "user"


def _get(segment: Any, name: str) -> Any:
    if isinstance(segment, dict):
        return segment.get(name)
    return getattr(segment, name, None)


def estimate_tokens(text: str) -> int:
    """粗估 token：CJK 约 1 字 1 token，其余约 4 字符 1 token。"""
    cjk = sum(1 for char in text if ord(char) > 0x2E7F)
    return cjk + (len(text) - cjk) // 4 + 1


def _chunk_id(cid: str, first_ref: str, last_ref: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"memory-chunk:{cid}:{first_ref}:{last_ref}"))


def chunk_segments(cid: str, segments: Sequence[Any]) -> list[ChunkRow]:
    """按安全边界把消息切成 ChunkRow（不写库）。"""
    cfg = get_memory_config().chunks
    chunks: list[ChunkRow] = []
    current: list[Any] = []
    tokens = 0

    def flush() -> None:
        nonlocal current, tokens
        if not current:
            return
        contents = [
            f"{_get(item, 'role') or 'message'}: {_get(item, 'content') or ''}".rstrip()
            for item in current
        ]
        refs = [str(_get(item, "ref") or "") for item in current]
        refs = [ref for ref in refs if ref]
        moments = [_get(item, "occurred_at") for item in current]
        moments = [moment for moment in moments if isinstance(moment, datetime)]
        sessions = {_get(item, "session_id") for item in current}
        session_id = next(iter(sessions)) if len(sessions) == 1 else None
        source_ref: dict[str, Any] = {}
        if refs:
            source_ref = {"kind": "chat_message", "id": refs[0]}
            if refs[-1] != refs[0]:
                source_ref["to"] = refs[-1]
        chunks.append(
            ChunkRow(
                chunk_id=_chunk_id(cid, refs[0], refs[-1]) if refs else str(uuid.uuid4()),
                cid=cid,
                session_id=session_id,
                content="\n".join(contents),
                message_from=moments[0] if moments else datetime.now(UTC),
                message_to=moments[-1] if moments else None,
                message_count=len(current),
                source_ref=source_ref,
                created_at=datetime.now(UTC),
            )
        )
        current = []
        tokens = 0

    for segment in segments:
        content = str(_get(segment, "content") or "")
        if not content.strip():
            continue
        size = estimate_tokens(content)
        over = len(current) >= cfg.max_messages or tokens + size > cfg.max_tokens
        starts_turn = (_get(segment, "role") or "") == _ROLE_TURN_START
        if current and over and starts_turn:
            flush()
        current.append(segment)
        tokens += size
        if len(current) == 1 and size >= cfg.max_tokens:
            flush()  # 超长单条自己成块
    flush()
    return chunks


def _embed_chunks(chunks: list[ChunkRow]) -> list[ChunkRow]:
    """尽力给块补向量；模型不可用就保持无向量（关键词通路仍可用）。"""
    try:
        if not bus_store_embed_run.bound:
            return chunks
        vectors = bus_store_embed_run([chunk.content for chunk in chunks]) or []
        if len(vectors) != len(chunks):
            return chunks
        label = ""
        if bus_inference_embed_identity.bound:
            identity = bus_inference_embed_identity() or {}
            label = str(identity.get("model") or "")
        return [
            replace(chunk, embedding=tuple(float(v) for v in vector), embedding_model=label)
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
    except Exception as exc:  # noqa: BLE001 —— 向量失败只降级
        logger.debug(f"语义块向量化失败,保留无向量块:{type(exc).__name__}: {exc}")
        return chunks


def write_chunks(backend: MemoryBackend, cid: str, segments: Iterable[Any]) -> int:
    """切块并写入（幂等）；返回本次写入的块数。"""
    chunks = chunk_segments(cid, list(segments))
    if not chunks:
        return 0
    # lite 不存向量列，没必要为它加载 embedding worker
    if backend.backend == "full":
        chunks = _embed_chunks(chunks)
    backend.insert_chunks(chunks)
    return len(chunks)


__all__ = ["chunk_segments", "estimate_tokens", "write_chunks"]
