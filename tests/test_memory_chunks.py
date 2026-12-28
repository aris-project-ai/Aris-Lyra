"""S10 T20 补口：语义块写入（切块规则、幂等、原文可检索）。"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta

from aris.memory import chunks as chunks_mod
from aris.memory.backends.base import ChunkRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.chunks import chunk_segments, estimate_tokens, write_chunks
from aris.memory.library import upgrade
from aris.memory.migrations import MigrationContext

NOW = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)


def _segments(count: int, *, chars: int = 20) -> list[dict]:
    out = []
    for index in range(count):
        role = "user" if index % 2 == 0 else "assistant"
        out.append(
            {
                "role": role,
                "content": f"{role} 第 {index} 条 " + "字" * chars,
                "ref": f"s:{index}",
                "occurred_at": NOW + timedelta(minutes=index),
                "session_id": "s",
            }
        )
    return out


def test_estimate_tokens_cjk_and_ascii() -> None:
    assert estimate_tokens("中文四个字") >= 4
    assert estimate_tokens("abcdefgh") == 3  # 8 / 4 + 1


def test_chunks_split_only_at_turn_start() -> None:
    """到条数信号后,只在下一个 user 之前切,不把 assistant 从它的 user 拆开。"""
    chunks = chunk_segments("c1", _segments(35))
    assert len(chunks) >= 2
    for chunk, nxt in itertools.pairwise(chunks):
        first_line = nxt.content.splitlines()[0]
        assert first_line.startswith("user:"), "新块必须从话轮起点开始"
        assert chunk.message_count <= 31, "最多越过一条把话轮收完"


def test_long_single_message_gets_own_chunk() -> None:
    segments = _segments(3, chars=5000)
    chunks = chunk_segments("c1", segments)
    assert chunks[0].message_count == 1


def test_chunk_ids_are_deterministic() -> None:
    first = [c.chunk_id for c in chunk_segments("c1", _segments(40))]
    second = [c.chunk_id for c in chunk_segments("c1", _segments(40))]
    assert first == second


def test_write_chunks_is_idempotent(tmp_path) -> None:
    """同一段重写不翻倍（块 id 确定 + 插入忽略冲突）。"""
    backend = LiteBackend(tmp_path / "mem.sqlite")
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.commit()
    try:
        segments = _segments(12)
        assert write_chunks(backend, "c1", segments) == 1
        assert write_chunks(backend, "c1", segments) == 1
        rows = backend.fetch_chunks("c1")
        assert len(rows) == 1
        assert rows[0].message_count == 12
        assert rows[0].source_ref["kind"] == "chat_message"
        assert "user 第 0 条" in rows[0].content
    finally:
        backend.close()


def test_full_backend_embeds_chunks(monkeypatch) -> None:
    """full 库写块时尽力补向量与模型标签；失败则保留无向量块。"""
    saved: list[ChunkRow] = []

    class FakeBackend:
        backend = "full"

        def insert_chunks(self, chunks: list[ChunkRow]) -> list[str]:
            saved.extend(chunks)
            return [c.chunk_id for c in chunks]

    def fake_embed(texts):
        return [[0.5, 0.5] for _ in texts]

    fake_embed.bound = True

    def fake_identity():
        return {"model": "demo-embed"}

    fake_identity.bound = True

    monkeypatch.setattr(chunks_mod, "bus_store_embed_run", fake_embed)
    monkeypatch.setattr(chunks_mod, "bus_inference_embed_identity", fake_identity)
    write_chunks(FakeBackend(), "c1", _segments(3))
    assert saved and saved[0].embedding == (0.5, 0.5)
    assert saved[0].embedding_model == "demo-embed"
