"""记忆库互转(full ↔ lite)与 JSONL 中间格式(`MEMORY.md` §13,S10 T16b)。

互转是**单个记忆库**的操作(不同库可以不同后端同时运行),流程按契约固定:

    先备份 → 停写 → 转换 → 校验 → 恢复

- **先备份**:经 `backup.snapshot`(库级快照,不停库);备份模块不可用就**拒绝执行**;
- **停写**:持 `<data>/state/instance.lock`(与 reindex 同一把),应用在跑就拒绝;
- **转换**:源库导出成 **JSONL**(每行一条 + `_table`),再导入目标存储;
  **保持同一个 `library_id`**(角色绑定不用改);full 目标最后重建向量,
  lite 目标丢弃向量、文本不丢;
- **校验**:逐表行数一致;失败保留源库、清掉目标。
"""

from __future__ import annotations

import json
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

from loguru import logger
from psycopg.rows import dict_row

from ...infra import instance_lock
from ..backends import dialect
from ..migrations import MigrationContext
from . import upgrade
from .discovery import discover
from .layout import locate, validate_library_id
from .meta import BACKEND_FULL, BACKEND_LITE

if TYPE_CHECKING:
    from ..backends.lite import LiteBackend
from aris.core.bus.backup import snapshot as bus_backup_snapshot
from aris.core.bus.inference.embed import dimension as bus_inference_embed_dimension
from aris.core.bus.inference.embed import identity as bus_inference_embed_identity
from aris.core.bus.inference.embed import run as bus_inference_embed_run

# 搬家的表(顺序 = 依赖:库元信息 → 条目 / 实体 → 关联 → 索引)
_TABLES = (
    "memory_library",
    "memory_entries",
    "memory_entities",
    "memory_identities",
    "memory_facts",
    "memory_event_entities",
    "memory_hits",
    "memory_sessions",
    "memory_conversations",
    "memory_chunks",
)
# 不搬的列:向量由目标重建(lite 直接丢),content_tsv 是派生索引
_SKIP_COLUMNS = {"embedding", "content_tsv"}
# SQLite 里存成 0/1 的布尔列(PG 目标要转回 bool)
_BOOL_COLUMNS = {"is_owner", "stale"}
# 源是 PG 时会读成 dict/list、写 SQLite 要转回字符串的 JSON 列
_JSON_COLUMNS = {
    "aliases",
    "nickname_history",
    "source_ref",
    "meta",
    "blocks",
    "tools",
    "reasoning_blocks",
    "source",
}


class ConvertError(RuntimeError):
    """互转前置条件不满足或校验失败(源库不动)。"""


class _Closable(Protocol):
    """可关闭的锁句柄（`instance_lock.held_handle` 的返回物）。"""

    def close(self) -> None: ...


# ------------------------------------------------------------------ 方言小工具


def _columns(conn: Any, backend: str, schema: str | None, table: str) -> list[str]:
    if backend == BACKEND_LITE:
        return [str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
        (schema, table),
    ).fetchall()
    return [str(row[0]) for row in rows]


def _read_rows(conn: Any, backend: str, schema: str | None, table: str) -> list[dict[str, Any]]:
    if backend == BACKEND_LITE:
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
        return [dict(row) for row in rows]
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(f'SELECT * FROM "{schema}"."{table}"')
        return [dict(row) for row in cur.fetchall()]


# ------------------------------------------------------------------ JSONL 中间格式


def export_jsonl(conn: Any, lib: str, backend: str, path: Path) -> dict[str, int]:
    """把整个库导出成 JSONL(每行 `_table` + 各列;不含向量)。返回各表条数。"""
    if backend == BACKEND_LITE:
        source = dialect.connect(locate(lib).sqlite)
        schema = None
    else:
        source = conn
        schema = locate(lib).schema
    counts: dict[str, int] = {}
    try:
        with path.open("w", encoding="utf-8") as handle:
            for table in _TABLES:
                columns = _columns(source, backend, schema, table)
                if not columns:
                    continue  # 旧库可能缺表
                rows = _read_rows(source, backend, schema, table)
                for row in rows:
                    data: dict[str, Any] = {"_table": table}
                    for key, value in row.items():
                        if key in _SKIP_COLUMNS:
                            continue
                        if isinstance(value, uuid.UUID):
                            value = str(value)
                        elif isinstance(value, datetime):
                            value = value.isoformat()
                        elif isinstance(value, (bytes, memoryview)):
                            value = bytes(value).hex()
                        elif key in _JSON_COLUMNS and isinstance(value, (dict, list)):
                            # JSON 列统一成字符串:目标方言(PG jsonb / SQLite TEXT)都吃它
                            value = json.dumps(value, ensure_ascii=False)
                        data[key] = value
                    handle.write(json.dumps(data, ensure_ascii=False) + "\n")
                counts[table] = len(rows)
    finally:
        if backend == BACKEND_LITE:
            source.close()
    return counts


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


# ------------------------------------------------------------------ 目标写入


def _adapt(column: str, value: Any, backend: str) -> tuple[str, Any]:
    """中性值 → (占位符, 目标值)。类型矩阵集中在这里,别散到调用点。

    | 中性值 | lite 目标 | full 目标 |
    |---|---|---|
    | datetime | ISO8601 字符串 | datetime 原样 |
    | bool | 0 / 1 | bool |
    | dict / list | JSON 文本 | JSON 文本 + `::jsonb` |
    | 其它 | 原样 | 原样 |
    """
    if backend == BACKEND_LITE:
        if isinstance(value, datetime):
            return "?", dialect.to_iso(value)
        if isinstance(value, bool):
            return "?", int(value)
        if isinstance(value, (dict, list)):
            return "?", json.dumps(value, ensure_ascii=False)
        return "?", value
    if column in _JSON_COLUMNS:
        return "%s::jsonb", value
    if column in _BOOL_COLUMNS:
        # SQLite 的布尔是 0/1,PG boolean 不收 smallint
        return "%s", bool(value)
    return "%s", value


def _write_row(conn: Any, backend: str, schema: str | None, table: str, row: dict) -> None:
    columns = list(row)
    if not columns:
        return
    marks: list[str] = []
    values: list[Any] = []
    for column in columns:
        mark, value = _adapt(column, row[column], backend)
        marks.append(mark)
        values.append(value)
    if backend == BACKEND_LITE:
        conn.execute(
            f"INSERT OR REPLACE INTO {table} ({','.join(columns)}) VALUES ({','.join(marks)})",
            values,
        )
        return
    column_sql = ", ".join(f'"{column}"' for column in columns)
    conn.execute(
        f'INSERT INTO "{schema}"."{table}" ({column_sql}) VALUES ({", ".join(marks)})',
        values,
    )


# ------------------------------------------------------------------ 主流程


def convert_library(
    library_id: str,
    to: str,
    *,
    conn: Any = None,
    backup_notes: str = "",
    backup: bool = True,
) -> dict[str, Any]:
    """把一个记忆库转到另一种后端(保持 `library_id`)。

    `to` = `memory`(full)/ `memory-lite`(lite);`conn` 是 PG 连接(full 侧读写要用)。
    备份不可用、应用在跑、目标已存在都拒绝执行。
    """
    lib = validate_library_id(library_id)
    to_backend = BACKEND_FULL if to in ("memory", "full") else BACKEND_LITE
    found = discover(lib, conn=conn)
    if found.meta is None or found.backend is None:
        raise ConvertError(f"记忆库不存在或未初始化:{lib}")
    if found.backend == to_backend:
        raise ConvertError(f"记忆库已经是 {to_backend},无需转换")
    if backup and not bus_backup_snapshot.bound:
        raise ConvertError("备份模块不可用:互转不可逆,必须先启用备份再转换")
    if to_backend == BACKEND_FULL and conn is None:
        raise ConvertError("转到 full 需要 PG 连接")
    handle = instance_lock.acquire()
    if handle is None:
        raise ConvertError("应用正在运行(instance.lock 被占用),先停止再转换")
    lock = cast(_Closable, instance_lock.held_handle(handle))
    target_lite = None
    source_dropped = False
    try:
        if backup:
            # 库级快照(部分备份):只备份这一个记忆库,不用停 PG
            done = bus_backup_snapshot(lib, notes=backup_notes or f"convert {lib} → {to_backend}")
            logger.info(f"互转前备份完成:{done.get('path') if isinstance(done, dict) else done}")
        else:
            logger.info("调用方已完成互转前备份,跳过内部备份")
        with tempfile.TemporaryDirectory(prefix="aris-convert-") as tmp:
            jsonl = Path(tmp) / "memory.jsonl"
            counts = export_jsonl(conn, lib, found.backend, jsonl)
            target_lite = _prepare_target(lib, to_backend, conn)
            written = _import_jsonl(conn, lib, to_backend, target_lite, jsonl)
            _verify(counts, written)
            if to_backend == BACKEND_FULL:
                _embed_imported(conn, lib)
            if target_lite is not None:
                target_lite.close()
                target_lite = None
            _drop_source(lib, found.backend, conn)
            source_dropped = True
        logger.success(f"互转完成:{lib} → {to_backend}")
        return {"library_id": lib, "backend": to_backend, "counts": written}
    except BaseException:
        if target_lite is not None:
            target_lite.close()
        if not source_dropped:
            # 源库还在:清掉半成品目标,别留下两个「同一个 library_id」的库
            _cleanup_target(lib, to_backend, conn)
        raise
    finally:
        lock.close()


def _prepare_target(lib: str, to_backend: str, conn: Any) -> LiteBackend | None:
    """建目标存储(full schema / lite 文件)并跑到最新结构。"""
    if to_backend == BACKEND_LITE:
        from ..backends.lite import LiteBackend

        path = locate(lib).sqlite
        if path.exists():
            raise ConvertError(f"目标 lite 文件已存在:{path}")
        backend = LiteBackend(path)
        upgrade.run(backend._conn, MigrationContext(backend=BACKEND_LITE, embedding_dim=0))
        backend._conn.commit()
        return backend
    schema = locate(lib).schema
    row = conn.execute(
        "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s", (schema,)
    ).fetchone()
    if row is not None:
        raise ConvertError(f"目标 schema 已存在:{schema}(源库可能仍在,先处理)")
    dim = int(bus_inference_embed_dimension())
    conn.execute(f'CREATE SCHEMA "{schema}"')
    conn.commit()
    upgrade.run(conn, MigrationContext(backend=BACKEND_FULL, embedding_dim=dim, schema=schema))
    conn.commit()
    return None


def _import_jsonl(
    conn: Any, lib: str, to_backend: str, target_lite: Any, path: Path
) -> dict[str, int]:
    """把 JSONL 写进目标;库元信息按目标后端改写。"""
    identity = bus_inference_embed_identity() or {}
    dim = int(bus_inference_embed_dimension()) if to_backend == BACKEND_FULL else None
    target_conn = target_lite._conn if target_lite is not None else conn
    schema = locate(lib).schema if to_backend == BACKEND_FULL else None
    written: dict[str, int] = {}
    column_cache: dict[str, set[str]] = {}
    for raw in _read_jsonl(path):
        table = str(raw.pop("_table"))
        if table not in column_cache:
            column_cache[table] = set(_columns(target_conn, to_backend, schema, table))
        columns = column_cache[table]
        row = {k: v for k, v in raw.items() if k in columns and k not in _SKIP_COLUMNS}
        if table == "memory_library":
            row["backend"] = to_backend
            if to_backend == BACKEND_FULL:
                row.update(
                    embedding_provider=identity.get("provider"),
                    embedding_model=identity.get("model"),
                    embedding_revision=identity.get("revision"),
                    embedding_dim=dim,
                )
            else:
                row.update(
                    embedding_provider=None,
                    embedding_model=None,
                    embedding_revision=None,
                    embedding_dim=None,
                )
        _write_row(target_conn, to_backend, schema, table, row)
        written[table] = written.get(table, 0) + 1
    target_conn.commit()
    return written


def _verify(source: dict[str, int], target: dict[str, int]) -> None:
    for table, before in source.items():
        if table == "memory_library":
            continue  # 每库一行,目标写入时改过 embedding 列
        after = target.get(table, 0)
        if before != after:
            raise ConvertError(f"{table} 行数不一致:源 {before},目标 {after}")


def _embed_imported(conn: Any, lib: str) -> None:
    """导入 full 后重建向量与中文分词列。"""
    from .. import tokenize
    from .rebuild import _model_label, _vector_literal

    identity = bus_inference_embed_identity() or {}
    label = _model_label(identity)
    schema = locate(lib).schema
    for table, id_column in (("memory_entries", "entry_id"), ("memory_chunks", "chunk_id")):
        rows = conn.execute(f'SELECT "{id_column}", content FROM "{schema}"."{table}"').fetchall()
        for start in range(0, len(rows), 16):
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
                        label,
                        tokenize.to_tsvector_text(texts[index]) or None,
                        row[0],
                    ),
                )
    conn.commit()


def _cleanup_target(lib: str, backend: str, conn: Any) -> None:
    """失败时清目标(只在源库还没删时调用)。"""
    try:
        if backend == BACKEND_LITE:
            path = locate(lib).sqlite
            for suffix in ("", "-wal", "-shm"):
                candidate = Path(str(path) + suffix)
                if candidate.exists():
                    candidate.unlink()
        elif conn is not None:
            conn.rollback()
            conn.execute(f'DROP SCHEMA IF EXISTS "{locate(lib).schema}" CASCADE')
            conn.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"清理失败的目标库失败:{exc}")


def _drop_source(lib: str, backend: str, conn: Any) -> None:
    """校验通过后删源:full 丢 schema、lite 删文件(含 WAL)。"""
    if backend == BACKEND_LITE:
        path = locate(lib).sqlite
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                candidate.unlink()
        return
    conn.execute(f'DROP SCHEMA "{locate(lib).schema}" CASCADE')
    conn.commit()


__all__ = ["ConvertError", "convert_library", "export_jsonl"]
