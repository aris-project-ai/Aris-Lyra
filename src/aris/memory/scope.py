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

from aris.core.bus.store import connect as bus_store_connect

from .backends.base import MemoryBackend
from .library.registry import library_id_for, open_library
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


@contextmanager
def memory_scope(context: Any = None) -> Iterator[MemoryScope]:
    """按当前上下文给出作用域(维护运行优先,否则按 cid 开库)。"""
    # 多角色并行维护时只认当前 cid 的运行,不能拿别人的后端
    run = current(getattr(context, "cid", None))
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
    library_id = library_id_for(cid)
    if not library_id:
        yield MemoryScope(cid=cid, backend=None)
        return

    with bus_store_connect() as conn, open_library(library_id, conn=conn) as backend:
        yield MemoryScope(cid=cid, backend=backend, conn=conn)


def commit_backend(backend: MemoryBackend | None, conn: Any = None) -> None:
    """提交写操作:lite 提交自己的连接,full 提交借来的 PG 连接。"""
    if backend is None:
        return
    from .backends.lite import LiteBackend

    if isinstance(backend, LiteBackend):
        backend._conn.commit()
    elif conn is not None:
        conn.commit()


def commit(scope: MemoryScope) -> None:
    """写工具提交(按钮一样的口径,只是从作用域取值)。"""
    commit_backend(scope.backend, scope.conn)


__all__ = ["MemoryScope", "commit", "memory_scope"]
