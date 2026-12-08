"""逐库迁移执行器：对**某一个**记忆库跑结构升级。

与 `store/migrate.py` 的区别（`MEMORY.md` §10）：

| | 全局 store 迁移 | 记忆库迁移 |
|---|---|---|
| 跟踪表 | `store_schema_migrations`（`(owner, version)` 唯一） | 库内 `memory_migrations` |
| 表达力 | 「这个版本跑过没有」 | 「A 库 v3、B 库 v1」（每库独立版本） |
| 目标 | 一个数据库 | 一个 schema（full）/ 一个文件（lite） |

## schema 必须显式限定（2026-12-08 修）

所有表引用都经 `_table()` 拼上 `context.schema`，**不用 `SET search_path`**。
早先的实现在这里写裸表名，结果所有记忆库的表都建进了 `public` 并互相撞名，
`memory_migrations` 也退化成全局一份——「逐库版本」完全失效。**测试当时还手动设了
`search_path`，替实现掩盖了这个缺陷**，所以测试全绿。

**迁移时机**：打开库时跑到最新（新建库直接建到最新）；`serve` 启动不遍历所有库
（避免启动期长事务）；`aris memory migrate` 显式全量升级。
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from ..migrations import LATEST_VERSION, MIGRATIONS, MemoryMigration, MigrationContext
from .meta import BACKEND_LITE, MIGRATIONS_TABLE


class MigrationDriftError(RuntimeError):
    """已应用的迁移被改写（同版本换了名字）。历史迁移不可改写。"""


def _table(context: MigrationContext, name: str) -> str:
    """表引用：full 带 schema，lite 用裸名。

    迁移执行器**自己的**跟踪表也必须走这里——否则会把版本记录写进 `public`。
    """
    if context.schema:
        from ...store.vector import qualified

        return qualified(name, context.schema)
    return name


def _fetch(conn: Any, context: MigrationContext, sql: str, params: tuple = ()) -> list[Any]:
    """执行查询并返回行。

    PG 的游标支持 `with`，sqlite3 的不支持——分开写，别指望统一。
    """
    if context.backend == BACKEND_LITE:
        return list(conn.execute(sql, params).fetchall())
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def _placeholder(context: MigrationContext) -> str:
    return "?" if context.backend == BACKEND_LITE else "%s"


def ensure_migrations_table(conn: Any, context: MigrationContext) -> None:
    """建迁移跟踪表（幂等）。

    **必须立刻提交**：psycopg 的 `conn.transaction()` 在已有隐式事务时会退化成
    SAVEPOINT，不提交等于「迁移跑完即回滚」（`store/migrate.py` 实测踩过
    「迁移报成功但表不存在」）。SQLite 也有同样的隐式事务语义。

    两套方言分开写：SQLite 不认 `timestamptz` / `now()`，时间列用 ISO8601 TEXT。
    """
    table = _table(context, MIGRATIONS_TABLE)
    if context.backend == BACKEND_LITE:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {table} (
                version    INTEGER PRIMARY KEY,
                name       TEXT    NOT NULL,
                applied_at TEXT    NOT NULL
            )
            """
        )
    else:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {table} (
                version    integer     PRIMARY KEY,
                name       text        NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    conn.commit()


def applied_versions(conn: Any, context: MigrationContext) -> dict[int, str]:
    """本库已应用的迁移：version → name。"""
    rows = _fetch(conn, context, f"SELECT version, name FROM {_table(context, MIGRATIONS_TABLE)}")
    return {int(row[0]): str(row[1]) for row in rows}


def _check_drift(applied: dict[int, str], migrations: Iterable[MemoryMigration]) -> None:
    """已应用的迁移被改名 → 快速失败（历史迁移不可改写）。"""
    for migration in migrations:
        recorded = applied.get(migration.version)
        if recorded is not None and recorded != migration.name:
            raise MigrationDriftError(
                f"迁移 {migration.id} 已应用为「{recorded}」，但当前代码里叫"
                f"「{migration.name}」——历史迁移不可改写，请新增版本号"
            )


def pending_versions(conn: Any, context: MigrationContext) -> list[MemoryMigration]:
    """本库尚未应用的迁移（升序）。"""
    ensure_migrations_table(conn, context)
    applied = applied_versions(conn, context)
    _check_drift(applied, MIGRATIONS)
    return [m for m in MIGRATIONS if m.version not in applied]


def _apply_one(conn: Any, migration: MemoryMigration, context: MigrationContext) -> None:
    """执行一条迁移并登记（已应用版本写进库内 `memory_migrations`）。

    SQLite 没有 `now()` 默认值，`applied_at` 由应用层写（ISO8601）；
    PG 交给列的 `DEFAULT now()`。
    """
    migration.up(conn, context)
    table = _table(context, MIGRATIONS_TABLE)
    ph = _placeholder(context)
    if context.backend == BACKEND_LITE:
        conn.execute(
            f"INSERT INTO {table} (version, name, applied_at) VALUES ({ph}, {ph}, {ph})",
            (migration.version, migration.name, datetime.now(UTC).isoformat()),
        )
        return
    conn.execute(
        f"INSERT INTO {table} (version, name) VALUES ({ph}, {ph})",
        (migration.version, migration.name),
    )


def run(conn: Any, context: MigrationContext, *, commit: bool = True) -> list[str]:
    """把本库升到最新，返回本次实际应用的迁移 id（幂等）。"""
    todos = pending_versions(conn, context)
    if not todos:
        logger.debug(f"记忆库结构已是最新（v{LATEST_VERSION}）")
        return []
    done: list[str] = []
    for migration in todos:
        logger.info(f"应用记忆库迁移 {migration.id} {migration.name}")
        try:
            # 每条迁移一个事务：失败则整条回滚，不留半截 schema。
            # PG 用 transaction() 上下文；SQLite 用显式 commit/rollback。
            if context.backend == BACKEND_LITE:
                try:
                    _apply_one(conn, migration, context)
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            else:
                with conn.transaction():
                    _apply_one(conn, migration, context)
        except Exception as exc:
            raise RuntimeError(f"记忆库迁移 {migration.id} 执行失败：{exc}") from exc
        done.append(migration.id)
    if commit:
        conn.commit()
    if done:
        logger.success(f"记忆库结构已升级，应用 {len(done)} 条：{', '.join(done)}")
    return done


def current_version(conn: Any, context: MigrationContext) -> int:
    """本库当前结构版本（`MAX(memory_migrations.version)`；空库 = 0）。"""
    ensure_migrations_table(conn, context)
    table = _table(context, MIGRATIONS_TABLE)
    rows = _fetch(conn, context, f"SELECT COALESCE(MAX(version), 0) FROM {table}")
    return int(rows[0][0]) if rows else 0


def needs_upgrade(conn: Any, context: MigrationContext) -> bool:
    """本库结构是否落后于代码（`aris memory migrate` 与 WebUI「升级库结构」用）。"""
    return current_version(conn, context) < LATEST_VERSION


__all__ = [
    "MigrationDriftError",
    "applied_versions",
    "current_version",
    "ensure_migrations_table",
    "needs_upgrade",
    "pending_versions",
    "run",
]
