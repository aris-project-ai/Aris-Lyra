"""记忆后端：full（PG + pgvector）与 lite（SQLite + FTS5）。

- `base.py` —— 协议与行类型（两后端共用）；
- `dialect.py` —— SQLite 方言小工具（差异只在这一层出现一次）；
- `shared.py` —— 两套实现共用的纯逻辑（行映射、过滤拼装）；
- `full.py` —— PG + pgvector；
- `lite.py` —— SQLite + FTS5。

上层（检索 / 注入 / 抽取 / 维护）**只认 `base.py` 的协议**，不 import 具体后端。
"""

from __future__ import annotations

from .base import (
    ChunkRow,
    ConversationRow,
    EntityRow,
    EntryRow,
    FactRow,
    MemoryBackend,
)

__all__ = [
    "ChunkRow",
    "ConversationRow",
    "EntityRow",
    "EntryRow",
    "FactRow",
    "MemoryBackend",
]
