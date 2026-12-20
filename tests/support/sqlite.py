"""测试用 SQLite 连接：与生产同款 WAL，并把 `synchronous` 调到 OFF。

为什么需要它：SQLite 默认是 rollback journal + `synchronous=FULL`，每次 commit
都 fsync；在 btrfs 上跑一遍完整记忆库迁移能从 0.3s 涨到 30s。测试不需要断电
持久性，所以关掉同步（生产连接在 `memory/backends/dialect.py`，保持 NORMAL）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


def open_sqlite(path: Path) -> sqlite3.Connection:
    """打开（必要时创建）一个测试用 SQLite 连接。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    return conn


__all__ = ["open_sqlite"]
