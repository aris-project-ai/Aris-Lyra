"""记忆访问的作用域:维护会话已持后端,主对话按 cid 现开库。

两套上下文共用同一批工具函数:

- **维护会话**(事件抽取 / 两周记):`maintain.run` 里有当前运行,直接用它的
  后端与窗口边界,不再开一次库;
- **主对话**:靠 `ToolContext.cid` → `memory.library_for` → 打开记忆库。

放独立模块是为了打断循环依赖:两个工具模块都 import 它,它不 import 任何工具。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .backends.base import MemoryBackend
from .library.registry import open_library
from .maintain.run import current


@dataclass(frozen=True)
class MemoryScope:
    """一次工具调用能看到的记忆视图。"""

    cid: str | None
    backend: MemoryBackend | None
    conn: Any = None  # 主对话路径的 PG 连接(写工具提交用);维护路径为 None
    window_from: datetime | None = None
    window_to: datetime | None = None

    @property
    def usable(self) -> bool:
        return self.cid is not None and self.backend is not None


def _library_for(cid: str) -> str | None:
    from ..core import call, has_service

    if not has_service("memory.library_for"):
        return None
    return call("memory.library_for", cid)


@contextmanager
def memory_scope(context: Any = None) -> Iterator[MemoryScope]:
    """按当前上下文给出作用域(维护运行优先,否则按 cid 开库)。"""
    run = current()
    if run is not None:
        yield MemoryScope(
            cid=run.cid,
            backend=run.backend,
            window_from=run.window_from,
            window_to=run.window_to,
        )
        return
    cid = getattr(context, "cid", None) if context is not None else None
    if not cid:
        yield MemoryScope(cid=None, backend=None)
        return
    library_id = _library_for(cid)
    if not library_id:
        yield MemoryScope(cid=cid, backend=None)
        return
    from ..core import call

    with call("store.connect") as conn, open_library(library_id, conn=conn) as backend:
        yield MemoryScope(cid=cid, backend=backend, conn=conn)


def commit(scope: MemoryScope) -> None:
    """写工具提交:lite 提交自己的连接,full 提交借来的 PG 连接。"""
    if scope.backend is None:
        return
    if scope.backend.backend == "lite":
        scope.backend._conn.commit()
    elif scope.conn is not None:
        scope.conn.commit()


__all__ = ["MemoryScope", "commit", "memory_scope"]
