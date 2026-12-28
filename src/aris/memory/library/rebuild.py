"""换 embedding 模型的影子 schema 重建(`MEMORY.md` §12.1,S10 T16b)。

思路是蓝绿:在**同一 PG 实例**里先建一个完整的新 schema(同结构、新维度),把数据全量
复制并重新嵌入,校验通过后在**一个事务**里改名切换:

    mem_<id12>            → retired_<id12>_<时间戳>   (保留 retention_days 天,可回滚)
    rebuild_<id12>_<ts>   → mem_<id12>                (新的正式库)

- 旧 schema 用 `retired_` 前缀:不再被「列库」认成记忆库,但保留期内可整体换回;
- 向量列与 `content_tsv` 不复制,统一重建(维度、分词都由新环境决定);
- 只对 full 库有意义:lite 不绑 embedding(`MEMORY.md` §13);
- **不原地改维度**,换变体(cpu/cuda)不触发重建(模型身份不变)。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from aris.core.bus.inference.embed import dimension as bus_inference_embed_dimension
from aris.core.bus.inference.embed import identity as bus_inference_embed_identity
from aris.core.bus.inference.embed import run as bus_inference_embed_run

from ..conf import get_memory_config
from ..migrations import MigrationContext
from . import upgrade
from .discovery import discover
from .layout import locate, validate_library_id
from .meta import BACKEND_FULL

REBUILD_PREFIX = "rebuild_"
RETIRED_PREFIX = "retired_"

# 原样复制的表(向量列与 content_tsv 单独重建)
_COPY_TABLES = (
    "memory_entries",
    "memory_entities",
    "memory_facts",
    "memory_event_entities",
    "memory_hits",
    "memory_sessions",
    "memory_conversations",
    "memory_chunks",
)
# 需要重新嵌入的表:(表, 主键列)
_REEMBED = (("memory_entries", "entry_id"), ("memory_chunks", "chunk_id"))


class RebuildError(RuntimeError):
    """重建前置条件不满足或校验失败(源库此时不动)。"""


def _id12(library_id: str) -> str:
    return validate_library_id(library_id).replace("-", "")[:12]


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d%H%M%S")


def _schema_exists(conn: Any, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s", (name,)
    ).fetchone()
    return row is not None


def _columns(conn: Any, schema: str, table: str) -> list[str]:
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
        (schema, table),
    ).fetchall()
    return [str(row[0]) for row in rows]


def _count(conn: Any, schema: str, table: str) -> int:
    row = conn.execute(f'SELECT count(*) FROM "{schema}"."{table}"').fetchone()
    return int(row[0]) if row else 0


def _model_label(identity: Mapping[str, object]) -> str:
    """行上的 embedding_model 标签:provider/model@revision。"""
    provider = identity.get("provider") or ""
    model = identity.get("model") or ""
    revision = identity.get("revision") or ""
    return f"{provider}/{model}" + (f"@{revision}" if revision else "")


def _vector_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{float(v):.8g}" for v in values) + "]"


def rebuild_vectors(
    conn: Any,
    library_id: str,
    *,
    identity: dict[str, Any] | None = None,
    dimension: int | None = None,
    progress: Any = None,
) -> dict[str, Any]:
    """把某个 full 记忆库换到当前 embedding 模型(影子 schema + 原子切换)。

    `identity` / `dimension` 缺省时从 `inference.embed.identity` / `.dimension` 取。
    返回 `{changed, schema, retired, dimension, counts}`;模型没变时 `changed=False`。
    """
    lib = validate_library_id(library_id)
    found = discover(lib, conn=conn)
    if found.backend != BACKEND_FULL or found.meta is None:
        raise RebuildError("只有 full 记忆库有向量,可以换 embedding;lite 不绑模型")
    ident = identity or bus_inference_embed_identity()
    dim = int(dimension or bus_inference_embed_dimension())
    if dim <= 0:
        raise RebuildError("拿不到当前 embedding 维度")
    new_identity = (
        str(ident.get("provider") or ""),
        str(ident.get("model") or ""),
        str(ident.get("revision") or ""),
    )
    if found.meta.identity() == new_identity and found.meta.embedding_dim == dim:
        logger.info("记忆库已绑定当前 embedding 模型,无需重建")
        return {"changed": False, "schema": locate(lib).schema, "dimension": dim}

    target = locate(lib).schema
    id12 = _id12(lib)
    shadow = f"{REBUILD_PREFIX}{id12}_{_stamp()}"
    while _schema_exists(conn, shadow):  # 同一秒重复执行也不撞名
        shadow += "x"
    logger.info(f"开始重建 {target} → {shadow}(维度 {dim})")
    conn.execute(f'CREATE SCHEMA "{shadow}"')
    conn.commit()

    try:
        upgrade.run(
            conn,
            MigrationContext(backend=BACKEND_FULL, embedding_dim=dim, schema=shadow),
        )
        conn.execute(
            f'INSERT INTO "{shadow}"."memory_library"'
            " (library_id, name, backend, embedding_provider, embedding_model,"
            "  embedding_revision, embedding_dim)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                lib,
                found.meta.name,
                BACKEND_FULL,
                new_identity[0] or None,
                new_identity[1] or None,
                new_identity[2] or None,
                dim,
            ),
        )
        conn.commit()
        _copy_tables(conn, target, shadow)
        conn.commit()
        _reembed(conn, shadow, _model_label(ident), progress=progress)
        conn.commit()
        counts = _verify(conn, target, shadow)
        retired = f"{RETIRED_PREFIX}{id12}_{_stamp()}"
        with conn.transaction():
            conn.execute(f'ALTER SCHEMA "{target}" RENAME TO "{retired}"')
            conn.execute(f'ALTER SCHEMA "{shadow}" RENAME TO "{target}"')
        logger.success(f"记忆库已切换到新 embedding({target},旧库 {retired} 保留)")
        return {
            "changed": True,
            "schema": target,
            "retired": retired,
            "dimension": dim,
            "counts": counts,
        }
    except BaseException:
        # 失败:影子 schema 整块丢掉,源库一行不动
        conn.rollback()
        try:
            conn.execute(f'DROP SCHEMA IF EXISTS "{shadow}" CASCADE')
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"清理影子 schema 失败({shadow})：{exc}")
        raise


def _copy_tables(conn: Any, source: str, target: str) -> None:
    """逐表复制公共列(去掉向量与 content_tsv,它们要重建)。"""
    for table in _COPY_TABLES:
        source_columns = _columns(conn, source, table)
        target_columns = set(_columns(conn, target, table))
        copied = [
            column
            for column in source_columns
            if column in target_columns and column not in ("embedding", "content_tsv")
        ]
        if not copied:
            continue
        column_sql = ", ".join(f'"{column}"' for column in copied)
        conn.execute(
            f'INSERT INTO "{target}"."{table}" ({column_sql})'
            f' SELECT {column_sql} FROM "{source}"."{table}"'
        )
        logger.debug(f"复制 {table}:{len(copied)} 列")


def _reembed(conn: Any, schema: str, model_label: str, *, progress: Any = None) -> None:
    """重新算向量与中文分词列(批量请求 embedding)。"""
    from .. import tokenize

    for table, id_column in _REEMBED:
        rows = conn.execute(f'SELECT "{id_column}", content FROM "{schema}"."{table}"').fetchall()
        total = len(rows)
        for start in range(0, total, 16):
            batch = rows[start : start + 16]
            texts = [str(row[1] or "") for row in batch]
            vectors = bus_inference_embed_run(texts)
            for index, (row, vector) in enumerate(zip(batch, vectors, strict=True)):
                conn.execute(
                    f'UPDATE "{schema}"."{table}" SET embedding = %s::vector,'
                    " embedding_model = %s, content_tsv = %s::tsvector"
                    f' WHERE "{id_column}" = %s',
                    (
                        _vector_literal(vector),
                        model_label,
                        tokenize.to_tsvector_text(texts[index]) or None,
                        row[0],
                    ),
                )
            if progress is not None:
                progress(table, min(start + 16, total), total)
        logger.debug(f"重嵌 {table}:{total} 行")


def _verify(conn: Any, source: str, target: str) -> dict[str, int]:
    """校验:行数一致 + 原表有的向量新表都有。失败抛错(切换前)。"""
    counts: dict[str, int] = {}
    for table in _COPY_TABLES:
        before = _count(conn, source, table)
        after = _count(conn, target, table)
        if before != after:
            raise RebuildError(f"{table} 行数不一致:原 {before},新 {after}")
        counts[table] = after
    for table, _ in _REEMBED:
        missing = conn.execute(
            f'SELECT count(*) FROM "{target}"."{table}" WHERE embedding IS NULL'
        ).fetchone()[0]
        if int(missing):
            raise RebuildError(f"{table} 有 {missing} 行没有新向量")
    return counts


# ------------------------------------------------------------------ 保留期与回滚


def list_retired(conn: Any, library_id: str | None = None) -> list[dict[str, Any]]:
    """列旧库(按名字里的时间戳),给回滚与清理用。"""
    prefix = f"{RETIRED_PREFIX}{_id12(library_id)}_" if library_id else RETIRED_PREFIX
    rows = conn.execute(
        "SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE %s",
        (prefix.replace("_", r"\_") + "%",),
    ).fetchall()
    items = []
    for (name,) in rows:
        stamp = str(name).rsplit("_", 1)[-1]
        try:
            moment = datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
        except ValueError:
            moment = None
        items.append({"schema": str(name), "created_at": moment})
    return sorted(items, key=lambda item: item["schema"])


def cleanup_retired(
    conn: Any, *, retention_days: int | None = None, now: datetime | None = None
) -> list[str]:
    """到期清理旧库(保留期 `storage.retention_days`,0 = 立刻删)。返回删掉的 schema。"""
    days = get_memory_config().storage.retention_days if retention_days is None else retention_days
    moment = now or datetime.now(UTC)
    dropped: list[str] = []
    for item in list_retired(conn):
        created = item["created_at"]
        if created is None:
            continue  # 认不出来历的名字不碰(不擅自删)
        if days == 0 or moment - created >= timedelta(days=days):
            conn.execute(f'DROP SCHEMA "{item["schema"]}" CASCADE')
            dropped.append(item["schema"])
    if dropped:
        conn.commit()
        logger.info(f"已清理过期旧记忆库 schema:{', '.join(dropped)}")
    return dropped


def rollback_vectors(conn: Any, library_id: str, retired_schema: str) -> str:
    """保留期内把绑定换回旧库(整体再切一次),返回当前 schema。"""
    lib = validate_library_id(library_id)
    target = locate(lib).schema
    if not _schema_exists(conn, retired_schema):
        raise RebuildError(f"旧库不存在:{retired_schema}")
    backup = f"{RETIRED_PREFIX}{_id12(lib)}_{_stamp()}"
    with conn.transaction():
        conn.execute(f'ALTER SCHEMA "{target}" RENAME TO "{backup}"')
        conn.execute(f'ALTER SCHEMA "{retired_schema}" RENAME TO "{target}"')
    logger.success(f"已回滚 {lib}:绑定回 {target}(被替换的 {backup} 仍按保留期清理)")
    return target


__all__ = [
    "REBUILD_PREFIX",
    "RETIRED_PREFIX",
    "RebuildError",
    "cleanup_retired",
    "list_retired",
    "rebuild_vectors",
    "rollback_vectors",
]
