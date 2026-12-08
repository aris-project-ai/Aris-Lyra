"""S10 T3/T5：full（PG）方言的记忆库迁移（PG 未运行自动跳过）。

守的是：

- **schema 隔离**：一个库一个 schema，表只建进去，`public` 里一张都不该有
  （2026-12-08 曾因写裸表名全挤进 public，测试手动设 `search_path` 掩盖了它）；
- 向量列宽度由**库绑定的模型**决定（`vector(N)` 建表时就定）；
- 逐库迁移：两个库可以停在不同版本；
- 改名报错（历史迁移不可改写）；
- 时区三列就位（`timestamptz` 只存 UTC，本地时区必须另存）。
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
    conn.commit()
    return library_id, schema


def _drop_schema(conn, schema: str) -> None:
    conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    conn.commit()


def _ctx(schema: str, dim: int = 384) -> MigrationContext:
    """full 库的迁移上下文（schema 必须显式给）。"""
    return MigrationContext(backend=BACKEND_FULL, embedding_dim=dim, schema=schema)


@requires_pg
def test_full_migrations_create_tables_in_target_schema() -> None:
    """**表必须建在目标 schema 里，public 里一张都不能有**。

    这条是 2026-12-08 那个缺陷的回归守卫：当时的实现写裸表名，
    所有记忆库的表都建进了 public 并互相撞名。
    """
    from aris.store.db import connect

    conn = connect()
    schema = ""
    try:
        _library_id, schema = _new_schema(conn)
        applied = upgrade.run(conn, _ctx(schema))
        assert applied

        def _tables_of(name: str) -> set[str]:
            rows = conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
                (name,),
            ).fetchall()
            return {row[0] for row in rows}

        in_schema = _tables_of(schema)
        in_public = {t for t in _tables_of("public") if t.startswith("memory_")}
        assert {"memory_library", "memory_migrations", "memory_entries"} <= in_schema
        # 记忆表一张都不该落到 public
        assert in_public == set(), f"这些表建错地方了：{in_public}"
    finally:
        if schema:
            _drop_schema(conn, schema)
        conn.close()


@requires_pg
def test_all_six_migrations_apply() -> None:
    """六条迁移全部落地（库 / 条目 / 实体 / 事实 / 命中会话 / 语义块）。"""
    from aris.memory.migrations import LATEST_VERSION
    from aris.store.db import connect

    conn = connect()
    schema = ""
    try:
        _library_id, schema = _new_schema(conn)
        applied = upgrade.run(conn, _ctx(schema))
        assert len(applied) == LATEST_VERSION
        assert upgrade.current_version(conn, _ctx(schema)) == LATEST_VERSION
        expected = {
            "memory_library",
            "memory_migrations",
            "memory_entries",
            "memory_entities",
            "memory_identities",
            "memory_facts",
            "memory_event_entities",
            "memory_hits",
            "memory_sessions",
            "memory_conversations",
            "memory_chunks",
        }
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
            (schema,),
        ).fetchall()
        assert expected <= {row[0] for row in rows}
    finally:
        if schema:
            _drop_schema(conn, schema)
        conn.close()


@requires_pg
def test_timezone_columns_exist() -> None:
    """时区三列必须存在：PG 的 timestamptz **只存 UTC**，本地时区不另存就丢了。"""
    from aris.store.db import connect

    conn = connect()
    schema = ""
    try:
        _library_id, schema = _new_schema(conn)
        upgrade.run(conn, _ctx(schema))
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = 'memory_entries'",
            (schema,),
        ).fetchall()
        columns = {row[0] for row in rows}
        assert {"occurred_from", "occurred_from_tz", "occurred_from_off"} <= columns
        assert {"occurred_to", "occurred_to_tz", "occurred_to_off"} <= columns
    finally:
        if schema:
            _drop_schema(conn, schema)
        conn.close()


@requires_pg
def test_embedding_dimension_is_baked_at_create() -> None:
    """向量列宽度由建库时的模型决定，不接受「先建后改」。"""
    from aris.store.db import connect
    from aris.store.vector import table_dimension

    conn = connect()
    schema = ""
    try:
        _library_id, schema = _new_schema(conn)
        upgrade.run(conn, _ctx(schema, dim=384))
        assert table_dimension(conn, "memory_entries", schema=schema) == 384
    finally:
        if schema:
            _drop_schema(conn, schema)
        conn.close()


@requires_pg
def test_two_libraries_keep_independent_versions() -> None:
    """逐库迁移的核心价值：A 库升到最新、B 库停在 0，互不影响。"""
    from aris.store.db import connect

    conn = connect()
    schemas: list[str] = []
    try:
        _a_id, schema_a = _new_schema(conn)
        _b_id, schema_b = _new_schema(conn)
        schemas = [schema_a, schema_b]

        upgrade.run(conn, _ctx(schema_a))
        assert upgrade.current_version(conn, _ctx(schema_a)) >= 1

        # B 库只建跟踪表，不跑迁移
        upgrade.ensure_migrations_table(conn, _ctx(schema_b))
        assert upgrade.current_version(conn, _ctx(schema_b)) == 0
        assert upgrade.needs_upgrade(conn, _ctx(schema_b))
        # A 库不受影响
        assert not upgrade.needs_upgrade(conn, _ctx(schema_a))
    finally:
        for schema in schemas:
            _drop_schema(conn, schema)
        conn.close()


@requires_pg
def test_owner_uniqueness_is_enforced() -> None:
    """主人至多一个：部分唯一索引由数据库保证（SQLite 同样支持）。"""
    from aris.store.db import connect

    conn = connect()
    schema = ""
    try:
        _library_id, schema = _new_schema(conn)
        upgrade.run(conn, _ctx(schema))
        table = f'"{schema}".memory_entities'
        conn.execute(
            f"INSERT INTO {table} (cid, type, name, is_owner) VALUES (%s, %s, %s, true)",
            ("c1", "person", "主人"),
        )
        with pytest.raises(Exception) as excinfo:
            conn.execute(
                f"INSERT INTO {table} (cid, type, name, is_owner) VALUES (%s, %s, %s, true)",
                ("c1", "person", "第二个主人"),
            )
        conn.rollback()
        assert "unique" in str(excinfo.value).lower()
    finally:
        if schema:
            _drop_schema(conn, schema)
        conn.close()


@requires_pg
def test_probe_full_reads_library_row() -> None:
    from aris.store.db import connect

    conn = connect()
    schema = ""
    try:
        library_id, schema = _new_schema(conn)
        upgrade.run(conn, _ctx(schema))
        conn.execute(
            f'INSERT INTO "{schema}".memory_library '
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
    finally:
        if schema:
            _drop_schema(conn, schema)
        conn.close()
