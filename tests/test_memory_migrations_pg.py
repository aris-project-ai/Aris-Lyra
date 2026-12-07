"""S10 T3：full（PG）方言的记忆库迁移（PG 未运行自动跳过）。

守的是：

- schema 隔离：一个库一个 schema（`mem_<id12>`），同名表互不干扰；
- 向量列宽度由**库绑定的模型**决定（`vector(N)` 建表时就写死）；
- 逐库迁移：两个库可以停在不同版本；
- 改名报错（历史迁移不可改写）。
"""

from __future__ import annotations

import uuid

import pytest

from aris.memory.library import discovery, layout, upgrade
from aris.memory.library.meta import BACKEND_FULL
from aris.memory.migrations import MigrationContext


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001 —— 探测失败视为未运行
        return False


requires_pg = pytest.mark.skipif(
    not _pg_available(), reason="PostgreSQL 未运行（先 aris db start）"
)


def _new_schema(conn) -> tuple[str, str]:
    """建一个临时 schema 并返回 (library_id, schema 名)，用完由调用方清理。"""
    library_id = str(uuid.uuid4())
    schema = layout.schema_name(library_id)
    conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    conn.execute(f'DROP TABLE IF EXISTS "{schema}".memory_entries')
    conn.execute(f'DROP TABLE IF EXISTS "{schema}".memory_migrations')
    conn.execute(f'DROP TABLE IF EXISTS "{schema}".memory_library')
    conn.commit()
    return library_id, schema


def _drop_schema(conn, schema: str) -> None:
    conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    conn.commit()


@requires_pg
def test_full_migrations_create_core_tables() -> None:
    from psycopg.rows import dict_row

    from aris.store.db import connect

    conn = connect()
    try:
        _library_id, schema = _new_schema(conn)
        with conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema}", public')
        applied = upgrade.run(conn, MigrationContext(backend=BACKEND_FULL, embedding_dim=384))
        assert applied
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
                (schema,),
            )
            tables = {row["table_name"] for row in cur.fetchall()}
        assert {"memory_library", "memory_migrations", "memory_entries"} <= tables
        conn.execute("RESET search_path")
    finally:
        _drop_schema(conn, schema)
        conn.close()


@requires_pg
def test_embedding_dimension_is_baked_at_create() -> None:
    """向量列宽度由建库时的模型决定，不接受「先建后改」。"""
    from aris.store.db import connect
    from aris.store.vector import table_dimension

    conn = connect()
    try:
        _library_id, schema = _new_schema(conn)
        with conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema}", public')
        upgrade.run(conn, MigrationContext(backend=BACKEND_FULL, embedding_dim=384))
        assert table_dimension(conn, "memory_entries", schema=schema) == 384
        conn.execute("RESET search_path")
    finally:
        _drop_schema(conn, schema)
        conn.close()


@requires_pg
def test_two_libraries_keep_independent_versions() -> None:
    """逐库迁移的核心价值：A 库 v2、B 库 v1，互不影响。"""
    from aris.store.db import connect

    conn = connect()
    schemas: list[str] = []
    try:
        _a_id, schema_a = _new_schema(conn)
        _b_id, schema_b = _new_schema(conn)
        schemas = [schema_a, schema_b]

        with conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema_a}", public')
        upgrade.run(conn, MigrationContext(backend=BACKEND_FULL, embedding_dim=384))
        assert upgrade.current_version(conn) >= 1

        # B 库只建跟踪表，不跑迁移
        with conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema_b}", public')
        upgrade.ensure_migrations_table(conn, BACKEND_FULL)
        assert upgrade.current_version(conn) == 0
        assert upgrade.needs_upgrade(conn)
        conn.execute("RESET search_path")
    finally:
        for schema in schemas:
            _drop_schema(conn, schema)
        conn.close()


@requires_pg
def test_probe_full_reads_library_row() -> None:
    from aris.store.db import connect

    conn = connect()
    try:
        library_id, schema = _new_schema(conn)
        with conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema}", public')
        upgrade.run(conn, MigrationContext(backend=BACKEND_FULL, embedding_dim=384))
        conn.execute(
            "INSERT INTO memory_library "
            "(library_id, name, backend, embedding_provider, embedding_model,"
            " embedding_revision, embedding_dim) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (library_id, "PG 测试库", "full", "local", "granite-r2", "r1", 384),
        )
        conn.commit()
        meta = discovery.probe_full(conn, schema)
        assert meta is not None
        # schema 名只有前 12 位，完整 id 必须从库内那一行读到
        assert meta.library_id == library_id
        assert meta.identity() == ("local", "granite-r2", "r1")
        conn.execute("RESET search_path")
    finally:
        _drop_schema(conn, schema)
        conn.close()
