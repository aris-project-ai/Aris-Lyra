"""S10 T16b：换 embedding 的影子 schema 重建（library/rebuild.py，真 PG）。

守的契约（`MEMORY.md` §12.1）：

- 影子 schema 全量重建 → 校验 → 原子切换；旧库保留、可回滚、到期清理；
- 模型身份不变时不重建（换变体不重写向量）；
- 维度来自模型元信息，不硬编码。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from aris.memory.library import layout, rebuild, upgrade
from aris.memory.migrations import MigrationContext

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _pg_available(), reason="PostgreSQL 未运行（先 aris db start）")


def _vec(dim: int, value: float = 0.1) -> str:
    return "[" + ",".join(str(value) for _ in range(dim)) + "]"


@pytest.fixture
def full_library():
    from aris.memory.backends.base import ChunkRow, EntryRow
    from aris.memory.backends.full import FullBackend
    from aris.store.db import connect

    conn = connect()
    library_id = str(uuid.uuid4())
    schema = layout.schema_name(library_id)
    conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    conn.commit()
    upgrade.run(conn, MigrationContext(backend="full", embedding_dim=384, schema=schema))
    conn.execute(
        f'INSERT INTO "{schema}".memory_library'
        " (library_id, name, backend, embedding_provider, embedding_model,"
        "  embedding_revision, embedding_dim)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (library_id, "测试库", "full", "local", "granite", "r1", 384),
    )
    backend = FullBackend(conn, schema)
    backend.insert_entries(
        [
            EntryRow(
                entry_id="",
                cid="c1",
                preset="mid",
                kind="event",
                content="第一件事",
                occurred_from=NOW,
                schema_version="v1",
                embedding=tuple([0.1] * 384),
            ),
            EntryRow(
                entry_id="",
                cid="c1",
                preset="mid",
                kind="event",
                content="第二件事",
                occurred_from=NOW,
                schema_version="v1",
                embedding=tuple([0.2] * 384),
            ),
        ]
    )
    backend.insert_chunks(
        [
            ChunkRow(
                chunk_id="",
                cid="c1",
                content="原文块",
                message_from=NOW,
                embedding=tuple([0.3] * 384),
            )
        ]
    )
    conn.commit()
    try:
        yield conn, library_id, schema
    finally:
        conn.rollback()
        for name in {schema, *{item["schema"] for item in rebuild.list_retired(conn, library_id)}}:
            conn.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
        conn.commit()
        conn.close()


def _fake_call(identity, dim):
    def _call(name, *args, **kwargs):
        if name == "inference.embed.identity":
            return identity
        if name == "inference.embed.dimension":
            return dim
        if name == "inference.embed":
            return [[0.5] * dim for _ in args[0]]
        raise AssertionError(f"unexpected {name}")

    return _call


def test_rebuild_switches_dimension_and_keeps_data(full_library, monkeypatch) -> None:
    conn, library_id, schema = full_library
    monkeypatch.setattr(
        rebuild,
        "call",
        _fake_call({"provider": "local", "model": "other", "revision": "r2"}, 8),
    )
    result = rebuild.rebuild_vectors(conn, library_id)
    assert result["changed"] is True
    assert result["dimension"] == 8
    assert result["retired"].startswith(rebuild.RETIRED_PREFIX)
    # 新库:维度、正文、向量都在
    row = conn.execute(f'SELECT embedding_dim FROM "{schema}".memory_library').fetchone()
    assert row[0] == 8
    contents = [
        r[0]
        for r in conn.execute(f'SELECT content FROM "{schema}".memory_entries ORDER BY content')
    ]
    assert contents == ["第一件事", "第二件事"]
    missing = conn.execute(
        f'SELECT count(*) FROM "{schema}".memory_entries WHERE embedding IS NULL'
    ).fetchone()[0]
    assert missing == 0
    # 旧库保留,可列可清
    retired = rebuild.list_retired(conn, library_id)
    assert [item["schema"] for item in retired] == [result["retired"]]
    dropped = rebuild.cleanup_retired(conn, retention_days=0, now=NOW + timedelta(days=1))
    assert result["retired"] in dropped


def test_rebuild_noop_when_identity_matches(full_library, monkeypatch) -> None:
    conn, library_id, _ = full_library
    monkeypatch.setattr(
        rebuild,
        "call",
        _fake_call({"provider": "local", "model": "granite", "revision": "r1"}, 384),
    )
    result = rebuild.rebuild_vectors(conn, library_id)
    assert result["changed"] is False
    assert rebuild.list_retired(conn, library_id) == []
