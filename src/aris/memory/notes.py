"""角色笔记:每角色一份独立 SQLite(`MEMORY.md` §7.4)。

- 路径 `<data>/characters/<cid>/notes.sqlite`:**不进记忆库**——切 full / lite / 换库都不丢,
  随角色目录一起备份、一起软删除,也不依赖记忆库是否初始化;
- 一条笔记 = **一段纯文本,第一行即标题**(不设 title 字段);
- 检索 `content LIKE` 全表扫(500 条 / 2 MB 量级,毫秒级),按 `updated_at` 倒序;
  **不用 FTS5 / trigram / 向量**;
- 上限来自 `memory.toml [notes]`:超限**拒绝并提示**,不静默截断。

`cid` 是目录名的一部分,必须先校验:它来自角色 id,但工具参数是模型可写的,
不校验就是目录穿越。
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..infra import paths
from .conf import get_memory_config

# 库内结构版本(PRAGMA user_version;库文件自带,不需要全局迁移表)
SCHEMA_VERSION = 1
# 与角色 cid 规则一致:字母数字开头,只含字母数字 / 下划线 / 连字符
_CID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
TABLE = "character_notes"


def validate_cid(cid: str) -> str:
    """校验 cid 可安全当目录名(拒绝路径分隔符、`.` / `..`)。"""
    clean = (cid or "").strip()
    if not _CID.fullmatch(clean) or clean in (".", ".."):
        raise ValueError(f"非法角色 id:{cid!r}")
    return clean


def notes_path(cid: str) -> Path:
    """角色笔记库路径 `<data>/characters/<cid>/notes.sqlite`。"""
    return paths.characters_dir() / validate_cid(cid) / "notes.sqlite"


@contextmanager
def open_notes(cid: str) -> Iterator[sqlite3.Connection]:
    """打开(必要时创建)该角色的笔记库并确保表结构最新。"""
    path = notes_path(cid)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                note_id    TEXT PRIMARY KEY,
                content    TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version < SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        yield conn
    finally:
        conn.close()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _limits() -> tuple[int, int]:
    notes = get_memory_config().notes
    return notes.max_count, notes.max_chars


def _row(row: sqlite3.Row, *, include_time: bool) -> dict[str, Any]:
    data: dict[str, Any] = {"note_id": row["note_id"], "content": row["content"]}
    if include_time:
        data["created_at"] = row["created_at"]
        data["updated_at"] = row["updated_at"]
    return data


def _escape_like(term: str) -> str:
    """LIKE 的转义(%,_ 和转义符本身),配合 ESCAPE。"""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def note_write(cid: str, content: str, note_id: str | None = None) -> dict[str, Any]:
    """新建或更新一条笔记;返回 `{ok, note_id}` 或 `{ok: False, error}`。"""
    text = content if content is not None else ""
    if not text.strip():
        return {"ok": False, "error": "笔记内容不能为空(第一行会当标题)"}
    max_count, max_chars = _limits()
    if len(text) > max_chars:
        return {
            "ok": False,
            "error": f"单条笔记最多 {max_chars} 字(现在 {len(text)}),请缩短",
        }
    moment = _now()
    with open_notes(cid) as conn:
        if note_id:
            cur = conn.execute(
                f"UPDATE {TABLE} SET content = ?, updated_at = ? WHERE note_id = ?",
                (text, moment, note_id),
            )
            if (cur.rowcount or 0) == 0:
                return {"ok": False, "error": f"没有这条笔记:{note_id}"}
        else:
            count = int(conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0])
            if count >= max_count:
                return {
                    "ok": False,
                    "error": f"笔记已达上限 {max_count} 条,请先删除不用的",
                }
            note_id = str(uuid.uuid4())
            conn.execute(
                f"INSERT INTO {TABLE} (note_id, content, created_at, updated_at)"
                " VALUES (?, ?, ?, ?)",
                (note_id, text, moment, moment),
            )
        conn.commit()
    return {"ok": True, "note_id": note_id}


def note_read(cid: str, note_id: str, *, include_time: bool = False) -> dict[str, Any]:
    """读一条笔记;默认不返回时间。"""
    with open_notes(cid) as conn:
        row = conn.execute(f"SELECT * FROM {TABLE} WHERE note_id = ?", (note_id,)).fetchone()
    if row is None:
        return {"ok": False, "error": f"没有这条笔记:{note_id}"}
    return {"ok": True, "note": _row(row, include_time=include_time)}


def note_search(
    cid: str, query: str | None = None, *, limit: int = 10, include_time: bool = False
) -> dict[str, Any]:
    """按内容子串搜(空 query = 最近更新);命中按 `updated_at` 倒序。"""
    size = max(1, min(int(limit), 100))
    with open_notes(cid) as conn:
        if query and query.strip():
            rows = conn.execute(
                f"SELECT * FROM {TABLE} WHERE content LIKE ? ESCAPE '\\'"
                " ORDER BY updated_at DESC LIMIT ?",
                (f"%{_escape_like(query.strip())}%", size),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM {TABLE} ORDER BY updated_at DESC LIMIT ?", (size,)
            ).fetchall()
    return {"ok": True, "notes": [_row(row, include_time=include_time) for row in rows]}


def note_delete(cid: str, note_id: str) -> dict[str, Any]:
    """删一条笔记。"""
    with open_notes(cid) as conn:
        cur = conn.execute(f"DELETE FROM {TABLE} WHERE note_id = ?", (note_id,))
        conn.commit()
    if (cur.rowcount or 0) == 0:
        return {"ok": False, "error": f"没有这条笔记:{note_id}"}
    return {"ok": True, "note_id": note_id}


__all__ = [
    "SCHEMA_VERSION",
    "note_delete",
    "note_read",
    "note_search",
    "note_write",
    "notes_path",
    "open_notes",
    "validate_cid",
]
