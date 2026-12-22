"""S10 T16b：full ↔ lite 互转（library/convert.py，真 PG）。

守的契约（`MEMORY.md` §13）：

- 单个记忆库互转、保持 library_id；
- 先备份（备份不可用拒绝）、停写（instance.lock）；
- JSONL 中间格式；full 侧重建向量；lite 侧丢向量不丢文本；
- 校验失败不动源库。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from aris.infra import paths
from aris.memory.backends.base import EntityRow, EntryRow, FactRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.library import convert, layout, registry, upgrade
from aris.memory.migrations import MigrationContext

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
CID = "c1"
DIM = 8


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _pg_available(), reason="PostgreSQL 未运行（先 aris db start）")


@pytest.fixture
def env(tmp_path, monkeypatch):
    """临时 <data> + 一个已初始化的 lite 记忆库 + PG 连接。"""
    from aris.store.db import connect

    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    library_id = str(uuid.uuid4())
    path = layout.sqlite_path(library_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    backend = LiteBackend(path)
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.execute(
        "INSERT INTO memory_library (library_id, name, backend, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (library_id, "测试库", "lite", NOW.isoformat(), NOW.isoformat()),
    )
    entity_id = backend.upsert_entity(
        EntityRow(entity_id="", cid=CID, type="person", name="老张", first_seen=NOW, last_seen=NOW)
    )
    backend.insert_entries(
        [
            EntryRow(
                entry_id="",
                cid=CID,
                preset="mid",
                kind="event",
                content="一起打游戏",
                occurred_from=NOW,
                occurred_from_tz="Asia/Shanghai",
                schema_version="v1",
                last_reinforced_at=NOW,
            )
        ]
    )
    backend.insert_fact(
        FactRow(
            fact_id="",
            cid=CID,
            subject_id=entity_id,
            predicate="likes",
            object_literal="游戏",
            confidence=0.9,
            source_kind="stated",
            weight=1024,
            valid_from=NOW,
        )
    )
    backend.link_identity(
        CID, entity_id, platform="matrix", user_id="@z:example", nickname="张哥", seen_at=NOW
    )
    backend._conn.commit()
    registry.close_all()
    conn = connect()
    try:
        yield library_id, path, backend, conn
    finally:
        conn.rollback()
        conn.execute(f'DROP SCHEMA IF EXISTS "{layout.schema_name(library_id)}" CASCADE')
        conn.commit()
        conn.close()
        registry.close_all()
        backend.close()


@pytest.fixture
def fake_call(monkeypatch):
    def _call(name, *args, **kwargs):
        if name == "backup.snapshot":
            return {"path": "/tmp/fake-backup.tar.zst"}
        if name == "inference.embed.identity":
            return {"provider": "local", "model": "m", "revision": "r", "similarity_floor": 0.0}
        if name == "inference.embed.dimension":
            return DIM
        if name == "inference.embed":
            return [[0.25] * DIM for _ in args[0]]
        raise AssertionError(f"unexpected bus call: {name}")

    monkeypatch.setattr(convert, "call", _call)


def test_lite_to_full_and_back(env, fake_call) -> None:
    library_id, path, _backend, conn = env
    result = convert.convert_library(library_id, "memory", conn=conn)
    assert result["backend"] == "full"
    assert not path.exists()  # 源删掉了
    schema = layout.schema_name(library_id)
    row = conn.execute(f'SELECT backend, embedding_dim FROM "{schema}".memory_library').fetchone()
    assert row == ("full", DIM)
    entries = conn.execute(f'SELECT content FROM "{schema}".memory_entries').fetchall()
    assert [r[0] for r in entries] == ["一起打游戏"]
    missing = conn.execute(
        f'SELECT count(*) FROM "{schema}".memory_entries WHERE embedding IS NULL'
    ).fetchone()[0]
    assert missing == 0
    assert conn.execute(f'SELECT count(*) FROM "{schema}".memory_facts').fetchone()[0] == 1
    assert conn.execute(f'SELECT count(*) FROM "{schema}".memory_identities').fetchone()[0] == 1

    # 再转回 lite:向量丢弃、文本不丢
    convert.convert_library(library_id, "memory-lite", conn=conn)
    exists = conn.execute(
        "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s", (schema,)
    ).fetchone()
    assert exists is None
    assert path.exists()
    lite = LiteBackend(path)
    try:
        meta = lite._conn.execute("SELECT backend FROM memory_library").fetchone()
        assert meta[0] == "lite"
        assert [r[0] for r in lite._conn.execute("SELECT content FROM memory_entries")] == [
            "一起打游戏"
        ]
        assert lite._conn.execute("SELECT count(*) FROM memory_facts").fetchone()[0] == 1
    finally:
        lite.close()


def test_convert_refuses_without_backup(env, monkeypatch) -> None:
    library_id, _path, _backend, conn = env
    monkeypatch.setattr(convert, "has_service", lambda name: False)
    with pytest.raises(convert.ConvertError, match="备份"):
        convert.convert_library(library_id, "memory", conn=conn)
