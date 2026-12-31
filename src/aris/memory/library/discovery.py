"""记忆库的发现与探测：列库、开库、判断「是否已初始化」（`MEMORY.md` §1.1）。

三条铁律：

1. **不设全局注册表**——每个库自己说自己是啥（读库内 `memory_library`）；
2. **不存 `initialized`**——能打开 + 核心表齐 = 已初始化，启动时现探；
3. **找不到库 = `uninitialized`**——不建表、不报错、不暴露记忆工具，不是错误。

打开顺序：**先探 lite 文件、再探 PG schema**——只用 lite 的用户不需要装 PG。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from loguru import logger

from ..migrations import CORE_TABLES
from .layout import list_sqlite_files, locate, validate_library_id
from .meta import BACKEND_FULL, BACKEND_LITE, MIGRATIONS_TABLE, TABLE, LibraryMeta, row_to_meta


@dataclass(frozen=True)
class Discovery:
    """一个库的发现结果。

    `meta is None` = 这个 id 对应的库不存在（或结构不全），按 `uninitialized` 处理。
    """

    library_id: str
    meta: LibraryMeta | None
    backend: str | None

    @property
    def initialized(self) -> bool:
        return self.meta is not None


def _lite_core_tables(conn: Any) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {str(row[0]) for row in rows}


def _full_core_tables(conn: Any, schema: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
            (schema,),
        )
        return {str(row[0]) for row in cur.fetchall()}


def probe_lite(path: Any) -> LibraryMeta | None:
    """打开 lite 文件并读 `memory_library`；结构不全或读不到 → None。"""
    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        logger.warning(f"打开 lite 记忆库失败（{path}）：{exc}")
        return None
    try:
        tables = _lite_core_tables(conn)
        if not set(CORE_TABLES) <= tables:
            return None
        conn.row_factory = sqlite3.Row
        row = conn.execute(f"SELECT * FROM {TABLE} LIMIT 1").fetchone()
        return row_to_meta(dict(row)) if row else None
    except sqlite3.Error as exc:
        logger.warning(f"读取 lite 记忆库元信息失败（{path}）：{exc}")
        return None
    finally:
        conn.close()


def probe_full(conn: Any, schema: str) -> LibraryMeta | None:
    """读某个 schema 里的 `memory_library`；结构不全或读不到 → None。

    注意：schema 名里的 id 只有前 12 位，**不能反推完整 `library_id`**，
    必须读库内那一行（这正是「不设全局注册表」的代价与代价的答案）。
    """
    from psycopg.rows import dict_row

    from ...core.sql import qualified

    tables = _full_core_tables(conn, schema)
    if not set(CORE_TABLES) <= tables:
        return None
    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT * FROM {qualified(TABLE, schema)} LIMIT 1")
            row = cur.fetchone()
    except Exception as exc:  # noqa: BLE001 —— 库坏了不该炸掉调用方
        logger.warning(f"读取记忆库元信息失败（schema={schema}）：{exc}")
        return None
    return row_to_meta(row) if row else None


def discover(library_id: str, *, conn: Any | None = None) -> Discovery:
    """探测一个库：先 lite 文件、再 PG schema。

    `conn` 为空时只在 lite 里找——PG 没起 / 没装也不该让 lite 用户报错。
    """
    clean = validate_library_id(library_id)
    location = locate(clean)
    if location.exists_lite:
        meta = probe_lite(location.sqlite)
        if meta is not None:
            return Discovery(library_id=clean, meta=meta, backend=BACKEND_LITE)
    if conn is not None:
        meta = probe_full(conn, location.schema)
        if meta is not None:
            return Discovery(library_id=clean, meta=meta, backend=BACKEND_FULL)
    return Discovery(library_id=clean, meta=None, backend=None)


def list_lite_libraries(*, conn: Any | None = None) -> list[LibraryMeta]:
    """扫描全部 lite 库（`<data>/memory/libraries/*.sqlite`）。"""
    metas: list[LibraryMeta] = []
    for path in list_sqlite_files():
        meta = probe_lite(path)
        if meta is not None:
            metas.append(meta)
    return metas


def list_full_libraries(conn: Any) -> list[LibraryMeta]:
    r"""扫描全部 full 库（`information_schema.schemata` 里 `mem\_%`）。

    PG 没起时调用方不该调这个；库结构不全的 schema 跳过并记 warning。
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'mem\\_%'"
        )
        schemas = [str(row[0]) for row in cur.fetchall()]
    metas: list[LibraryMeta] = []
    for schema in schemas:
        meta = probe_full(conn, schema)
        if meta is not None:
            metas.append(meta)
        else:
            logger.warning(f"schema {schema} 缺少记忆库核心表，跳过")
    return metas


def list_all_libraries(*, conn: Any | None = None) -> list[LibraryMeta]:
    """列全部库（lite + full），按 `created_at` 倒序。

    PG 没起时只返回 lite 库并记 warning——**不报错**（`MEMORY.md` §1.1）。
    """
    metas = list_lite_libraries()
    if conn is not None:
        try:
            metas.extend(list_full_libraries(conn))
        except Exception as exc:  # noqa: BLE001 —— PG 不可用只影响 full 库可见性
            logger.warning(f"列出 full 记忆库失败（PG 不可用？）：{exc}")
    # 两后端的时间列类型不同（TEXT / timestamptz），meta 层已统一成 datetime；
    # 这里再按时间戳比较，None 不参与排序
    metas.sort(key=lambda m: m.created_at.timestamp() if m.created_at else 0.0, reverse=True)
    return metas


def latest_version(conn: Any) -> int:
    """本库结构版本（`MAX(memory_migrations.version)`，空 = 0）。"""
    row = conn.execute(f"SELECT COALESCE(MAX(version), 0) FROM {MIGRATIONS_TABLE}").fetchone()
    return int(row[0]) if row else 0


__all__ = [
    "Discovery",
    "discover",
    "latest_version",
    "list_all_libraries",
    "list_full_libraries",
    "list_lite_libraries",
    "probe_full",
    "probe_lite",
]
