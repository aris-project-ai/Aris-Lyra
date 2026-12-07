"""记忆库的结构迁移定义（两套方言，同一套语义）。

**逐库执行**，不用全局 `store_schema_migrations`（`MEMORY.md` §10）：
全局表按 `(owner, version)` 唯一，表达不了「A 库升到 v3、B 库还停在 v1」——
每个记忆库是独立实例，各有自己的结构版本，所以记在库内的 `memory_migrations`。

本文件只放 **DDL 定义**；执行器在 `library/upgrade.py`（对某一个库执行）。
两者分开是为了避免像 `store/migrate.py` 那样一个文件既定义又执行。

**迁移不可改写**：一旦发布只追加新版本；`(version, name)` 在同一个库里必须一致，
改名即报错（与 `store/migrate.py` 的 `_check_drift` 同语义）。

**向量维度由库绑定**：`memory_entries.embedding` 的宽度在建库时按绑定的 embedding
模型写死（`vector(N)`），所以带向量的迁移需要 `context`（见 `MigrationContext`），
不能只靠 `conn`。换模型 = 影子表全量重建，**不在原地改维度**。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# 每个记忆库都必须有的核心表（探测「是否已初始化」时按它判断）
CORE_TABLES: tuple[str, ...] = (
    "memory_library",
    "memory_migrations",
    "memory_entries",
)


@dataclass(frozen=True)
class MigrationContext:
    """执行一条迁移时需要的库上下文。"""

    backend: str
    embedding_dim: int


@dataclass(frozen=True)
class MemoryMigration:
    """一条记忆库迁移：`version` 在库内递增，`up` 只做 DDL。"""

    version: int
    name: str
    up: Callable[[Any, MigrationContext], None]

    @property
    def id(self) -> str:
        return f"memory:{self.version:03d}"


def _v001_library(conn: Any, ctx: MigrationContext) -> None:
    """库自描述 + 结构版本。

    **两套方言必须分开写**：SQLite 不认 `uuid` / `timestamptz` / `now()`，
    时间列一律 ISO8601 TEXT（由应用层写入）。
    """
    if ctx.backend == "full":
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_library (
                library_id         uuid        PRIMARY KEY,
                name               text        NOT NULL,
                backend            text        NOT NULL,
                embedding_provider text,
                embedding_model    text,
                embedding_revision text,
                embedding_dim      integer,
                created_at         timestamptz NOT NULL DEFAULT now(),
                updated_at         timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_migrations (
                version    integer     PRIMARY KEY,
                name       text        NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_library (
            library_id         TEXT    PRIMARY KEY,
            name               TEXT    NOT NULL,
            backend            TEXT    NOT NULL,
            embedding_provider TEXT,
            embedding_model    TEXT,
            embedding_revision TEXT,
            embedding_dim      INTEGER,
            created_at         TEXT    NOT NULL,
            updated_at         TEXT    NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_migrations (
            version    INTEGER PRIMARY KEY,
            name       TEXT    NOT NULL,
            applied_at TEXT    NOT NULL
        )
        """
    )


def _v002_entries(conn: Any, ctx: MigrationContext) -> None:
    """记忆条目（事件 / compact / 两周记三层产物）。

    `embedding` 的宽度由**库绑定的模型**决定（`vector(N)`）；lite 没有向量列，
    同一张表在 SQLite 里只是少了那一列、时间与 JSON 用 TEXT。
    """
    if ctx.backend == "full":
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS memory_entries (
                entry_id           uuid        PRIMARY KEY,
                cid                text        NOT NULL,
                preset             text        NOT NULL,
                kind               text        NOT NULL,
                importance         real,
                mood               text,
                content            text        NOT NULL,
                brief              text,
                occurred_from      timestamptz NOT NULL,
                occurred_to        timestamptz,
                weight             integer     NOT NULL DEFAULT 128,
                hit_count          integer     NOT NULL DEFAULT 0,
                last_reinforced_at timestamptz NOT NULL DEFAULT now(),
                embedding          vector({ctx.embedding_dim}),
                embedding_model    text,
                session_id         text,
                source_ref         jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
                schema_version     text        NOT NULL,
                pinned_at          timestamptz,
                visibility         text        NOT NULL DEFAULT 'normal',
                stale              boolean     NOT NULL DEFAULT false,
                meta               jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
                created_at         timestamptz NOT NULL DEFAULT now(),
                deleted_at         timestamptz
            )
            """
        )
    else:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_entries (
                entry_id           TEXT    PRIMARY KEY,
                cid                TEXT    NOT NULL,
                preset             TEXT    NOT NULL,
                kind               TEXT    NOT NULL,
                importance         REAL,
                mood               TEXT,
                content            TEXT    NOT NULL,
                brief              TEXT,
                occurred_from      TEXT    NOT NULL,
                occurred_to        TEXT,
                weight             INTEGER NOT NULL DEFAULT 128,
                hit_count          INTEGER NOT NULL DEFAULT 0,
                last_reinforced_at TEXT    NOT NULL,
                embedding_model    TEXT,
                session_id         TEXT,
                source_ref         TEXT    NOT NULL DEFAULT '{}',
                schema_version     TEXT    NOT NULL,
                pinned_at          TEXT,
                visibility         TEXT    NOT NULL DEFAULT 'normal',
                stale              INTEGER NOT NULL DEFAULT 0,
                meta               TEXT    NOT NULL DEFAULT '{}',
                created_at         TEXT    NOT NULL,
                deleted_at         TEXT
            )
            """
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS memory_entries_cid_recent "
        "ON memory_entries (cid, preset, kind, occurred_from DESC)"
    )


MIGRATIONS: tuple[MemoryMigration, ...] = (
    MemoryMigration(1, "library", _v001_library),
    MemoryMigration(2, "entries", _v002_entries),
)

# 最新结构版本（= MAX(version)；不另存一份 schema_version，避免两个真相）
LATEST_VERSION = max(m.version for m in MIGRATIONS)


__all__ = [
    "CORE_TABLES",
    "LATEST_VERSION",
    "MIGRATIONS",
    "MemoryMigration",
    "MigrationContext",
]
