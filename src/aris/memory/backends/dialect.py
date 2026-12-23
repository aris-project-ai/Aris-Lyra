"""SQLite 特有的小工具：连接、pragma、时间与 JSON 的方言转换。

## 为什么单独一个文件

SQLite 与 psycopg 的差异是**成片出现**的：DDL 类型、游标、事务、时间、JSON、占位符。
把它们集中在这里，后端实现里就不用到处写 `if backend == "lite"`——
差异只在这一层出现一次（`AGENTS.md` §11 有这条陷阱）。

## 关键约定

- **时间一律 ISO8601 TEXT**，含偏移（如 `2026-12-09T00:30:00+08:00`）：
  SQLite 没有 `timestamptz`，字符串保序且可比较，自带时区信息；
- **JSON 一律 TEXT**，写入用 `json.dumps(ensure_ascii=False)`；
- **占位符是 `?`**（psycopg 是 `%s`）；
- **没有 `with conn.cursor()`**（sqlite3 的游标不支持上下文管理器）；
- **没有 `conn.transaction()`**（显式 `commit` / `rollback`）。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def connect(path: Path) -> sqlite3.Connection:
    """打开或新建 lite 库，并设好 pragma。

    pragma 的选择理由（契约 §13）：

    - `WAL`：读写不互相阻塞——记忆写入与检索会交错发生；
    - `synchronous=NORMAL`：WAL 下已足够安全，比 FULL 快得多（手机被杀也不丢已提交数据）；
    - `temp_store=MEMORY`：排序 / 临时表放内存，注入查询要排序 `w_eff`；
    - `foreign_keys=ON`：默认是关的，忘了开会静默接受悬空引用。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # 同一连接会跨线程复用（工具在 worker 线程执行，后端实例缓存在进程里）；
    # 串行由上层保证（每 cid 一条队列），这里只放开 sqlite3 的线程检查。
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA cache_size=-16000")  # 约 16 MiB
    conn.commit()
    return conn


def analyze(conn: sqlite3.Connection) -> None:
    """轻量 `ANALYZE`（启动时一次）。让查询规划器有统计可用，代价可忽略。"""
    conn.execute("ANALYZE")
    conn.commit()


# ---------------------------------------------------------------- 时间


def to_iso(moment: datetime | None) -> str | None:
    """aware datetime → ISO8601 字符串（保序、可比较、自带偏移）。

    naive 时间按 UTC 处理并**记日志**——静默当本地时间会让跨时区数据错乱。
    """
    if moment is None:
        return None
    if moment.tzinfo is None:
        from loguru import logger

        logger.warning(f"naive datetime 落 lite 库，按 UTC 解释：{moment}")
        moment = moment.replace(tzinfo=UTC)
    return moment.isoformat()


def from_iso(text: str | None) -> datetime | None:
    """ISO8601 字符串 → aware datetime（解析不了返回 None）。"""
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


# ---------------------------------------------------------------- JSON


def to_json(value: Any) -> str:
    """Python 值 → JSON TEXT（保中文可读，便于直接看库）。"""
    return json.dumps(value, ensure_ascii=False)


def from_json(text: str | None, default: Any = None) -> Any:
    """JSON TEXT → Python 值（坏数据返回 default，不抛）。"""
    if not text:
        return default if default is not None else {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return default if default is not None else {}


def now_iso() -> str:
    """当前时刻的 ISO8601（UTC）。"""
    return datetime.now(UTC).isoformat()


__all__ = [
    "analyze",
    "connect",
    "from_iso",
    "from_json",
    "now_iso",
    "to_iso",
    "to_json",
]
