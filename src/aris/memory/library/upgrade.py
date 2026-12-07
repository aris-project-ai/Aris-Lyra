"""逐库迁移执行器：对**某一个**记忆库跑结构升级。

与 `store/migrate.py` 的区别（`MEMORY.md` §10）：

| | 全局 store 迁移 | 记忆库迁移 |
|---|---|---|
| 跟踪表 | `store_schema_migrations`（`(owner, version)` 唯一） | 库内 `memory_migrations` |
| 表达力 | 「这个版本跑过没有」 | 「A 库 v3、B 库 v1」（每库独立版本） |
| 目标 | 一个数据库 | 一个 schema（full）/ 一个文件（lite） |

**迁移时机**：打开库时跑到最新（新建库直接建到最新）；`serve` 启动不遍历所有库
（避免启动期长事务）；`aris memory migrate` 显式全量升级。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from loguru import logger

from ..migrations import LATEST_VERSION, MIGRATIONS, MemoryMigration, MigrationContext
from .meta import BACKEND_FULL, BACKEND_LITE, MIGRATIONS_TABLE


class MigrationDriftError(RuntimeError):
    """已应用的迁移被改写（同版本换了名字）。历史迁移不可改写。"""


def applied_versions(conn: Any, backend: str = BACKEND_FULL) -> dict[int, str]:
    """本库已应用的迁移：version → name。

    PG 的游标支持 `with`，sqlite3 的不支持——分开写，别指望统一。
    """
    sql = f"SELECT version, name FROM {MIGRATIONS_TABLE}"
    if backend == BACKEND_LITE:
        rows = conn.execute(sql).fetchall()
    else:
        with conn.cursor() as cur:
            cur.execute(sql)
            rows = cur.fetchall()
    return {int(row[0]): str(row[1]) for row in rows}


def ensure_migrations_table(conn: Any, backend: str = BACKEND_FULL) -> None:
    """建迁移跟踪表（幂等）。

    **必须立刻提交**：psycopg 的 `conn.transaction()` 在已有隐式事务时会退化成
    SAVEPOINT，不提交等于「迁移跑完即回滚」（`store/migrate.py` 实测踩过
    「迁移报成功但表不存在」）。SQLite 也有同样的隐式事务语义。

    两套方言分开写：SQLite 不认 `timestamptz` / `now()`，时间列用 ISO8601 TEXT。
    """
    if backend == BACKEND_LITE:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_migrations (
                version    INTEGER PRIMARY KEY,
                name       TEXT    NOT NULL,
                applied_at TEXT    NOT NULL
            )
            """
        )
    else:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_migrations (
                version    integer     PRIMARY KEY,
                name       text        NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    conn.commit()


def _check_drift(applied: dict[int, str], migrations: Iterable[MemoryMigration]) -> None:
    """已应用的迁移被改名 → 快速失败（历史迁移不可改写）。"""
    for migration in migrations:
        recorded = applied.get(migration.version)
        if recorded is not None and recorded != migration.name:
            raise MigrationDriftError(
                f"迁移 {migration.id} 已应用为「{recorded}」，但当前代码里叫"
                f"「{migration.name}」——历史迁移不可改写，请新增版本号"
            )


def _apply_one(
    conn: Any, migration: MemoryMigration, context: MigrationContext, placeholder: str
) -> None:
    """执行一条迁移并登记（已应用版本写进库内 `memory_migrations`）。

    SQLite 没有 `now()` 默认值，`applied_at` 由应用层写（ISO8601）；
    PG 交给列的 `DEFAULT now()`。
    """
    migration.up(conn, context)
    if context.backend == BACKEND_LITE:
        from datetime import UTC, datetime

        conn.execute(
            f"INSERT INTO {MIGRATIONS_TABLE} (version, name, applied_at)"
            f" VALUES ({placeholder}, {placeholder}, {placeholder})",
            (migration.version, migration.name, datetime.now(UTC).isoformat()),
        )
        return
    conn.execute(
        f"INSERT INTO {MIGRATIONS_TABLE} (version, name) VALUES ({placeholder}, {placeholder})",
        (migration.version, migration.name),
    )


def pending_versions(conn: Any, context: MigrationContext) -> list[MemoryMigration]:
    """本库尚未应用的迁移（升序）。"""
    ensure_migrations_table(conn, context.backend)
    applied = applied_versions(conn, context.backend)
    _check_drift(applied, MIGRATIONS)
    return [m for m in MIGRATIONS if m.version not in applied]


def run(conn: Any, context: MigrationContext, *, commit: bool = True) -> list[str]:
    """把本库升到最新，返回本次实际应用的迁移 id（幂等）。"""
    todos = pending_versions(conn, context)
    if not todos:
        logger.debug(f"记忆库结构已是最新（v{LATEST_VERSION}）")
        return []
    placeholder = "%s" if context.backend == BACKEND_FULL else "?"
    done: list[str] = []
    for migration in todos:
        logger.info(f"应用记忆库迁移 {migration.id} {migration.name}")
        try:
            # 每条迁移一个事务：失败则整条回滚，不留半截 schema。
            # PG 用 transaction() 上下文；SQLite 用显式 commit/rollback（sqlite3
            # 的连接没有 transaction() 方法）。
            if context.backend == BACKEND_FULL:
                with conn.transaction():
                    _apply_one(conn, migration, context, placeholder)
            else:
                try:
                    _apply_one(conn, migration, context, placeholder)
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
        except Exception as exc:
            raise RuntimeError(f"记忆库迁移 {migration.id} 执行失败：{exc}") from exc
        done.append(migration.id)
    if commit:
        conn.commit()
    if done:
        logger.success(f"记忆库结构已升级，应用 {len(done)} 条：{', '.join(done)}")
    return done


def current_version(conn: Any, backend: str = BACKEND_FULL) -> int:
    """本库当前结构版本（`MAX(memory_migrations.version)`；空库 = 0）。"""
    ensure_migrations_table(conn, backend)
    sql = f"SELECT COALESCE(MAX(version), 0) FROM {MIGRATIONS_TABLE}"
    if backend == BACKEND_LITE:
        row = conn.execute(sql).fetchone()
    else:
        with conn.cursor() as cur:
            cur.execute(sql)
            row = cur.fetchone()
    return int(row[0]) if row else 0


def needs_upgrade(conn: Any, backend: str = BACKEND_FULL) -> bool:
    """本库结构是否落后于代码（`aris memory migrate` 与 WebUI「升级库结构」用）。"""
    return current_version(conn, backend) < LATEST_VERSION


__all__ = [
    "MigrationDriftError",
    "applied_versions",
    "current_version",
    "ensure_migrations_table",
    "needs_upgrade",
    "pending_versions",
    "run",
]
