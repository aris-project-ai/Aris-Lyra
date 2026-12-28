"""按库打开后端：`library_id` → 后端实例（S10 T8）。

**这一层只做「开库」**：先探 lite 文件、再探 PG schema（`MEMORY.md` §1.1 已定的打开顺序），
打开时确保结构迁移到最新版，然后把能用的后端交出去。

两套后端的生命周期不对称，写死在下：

- **lite**：连接由后端自持（`LiteBackend(path)`），进程内按 `library_id` 缓存一个实例；
- **full**：连接归 `store` 池管，后端只借用不能长持——每次借用都在调用内
  `with call("store.connect")` 完成，实例构造出来就用完丢弃。

cid → library 的绑定读取在角色系统（T16）补齐之前，调用方按 `library_id` 直接取库；
取不到（库不存在 / 未初始化）一律降级返回空，不抛错、不建表。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from loguru import logger

from aris.core.bus.character import list as bus_character_list

from ..migrations import MigrationContext
from . import upgrade
from .discovery import discover
from .layout import locate, validate_library_id
from .meta import BACKEND_FULL, BACKEND_LITE

_lite_cache: dict[str, Any] = {}


def library_id_for(cid: str) -> str | None:
    """cid → 记忆库 id（绑定写在 `character.toml` 的 `library_id`）。

    没有绑定 = `uninitialized`（不是错误）。角色模块缺席时返回 None。
    """

    if not bus_character_list.bound:
        return None
    for role in bus_character_list() or []:
        role_cid = role.get("cid") if isinstance(role, dict) else getattr(role, "cid", None)
        if role_cid != cid:
            continue
        if isinstance(role, dict):
            value = role.get("library_id")
            return value if isinstance(value, str) else None
        return getattr(role, "library_id", None)
    return None


def _ensure_lite_upgraded(backend: Any, library_id: str) -> None:
    """lite 打开后确认结构最新（只对落后于代码的库跑迁移）。"""
    ctx = MigrationContext(backend=BACKEND_LITE, embedding_dim=0)
    if upgrade.needs_upgrade(backend._conn, ctx):
        upgrade.run(backend._conn, ctx)
        backend._conn.commit()
        logger.info(f"记忆库 {library_id} 结构已升级到最新")


def _ensure_full_upgraded(conn: Any, schema: str, meta: Any) -> None:
    """full 打开时确认结构最新（维度从库元信息读，不写死）。"""
    dim = int(meta.embedding_dim or 0)
    ctx = MigrationContext(backend=BACKEND_FULL, embedding_dim=dim, schema=schema)
    if upgrade.needs_upgrade(conn, ctx):
        upgrade.run(conn, ctx)
        conn.commit()
        logger.info(f"记忆库 {meta.library_id} 结构已升级到最新")


@contextmanager
def open_library(library_id: str, *, conn: Any) -> Iterator[Any | None]:
    """按 `library_id` 借到一个后端；库不存在 / 未初始化 → `None`（调用方降级）。

    `conn` 是借来的 PG 连接（full 探库与建后端都要用；lite 库不碰它）。
    lite 实例进程内缓存、跨调用复用；full 每次借用当场构造、用完即弃。
    """
    from ..backends.full import FullBackend
    from ..backends.lite import LiteBackend

    clean = validate_library_id(library_id)
    found = discover(clean, conn=conn)
    if not found.initialized or found.meta is None:
        yield None
        return
    if found.backend == BACKEND_LITE:
        backend = _lite_cache.get(clean)
        if backend is None:
            backend = LiteBackend(locate(clean).sqlite)
            _ensure_lite_upgraded(backend, clean)
            _lite_cache[clean] = backend
        yield backend
        return
    _ensure_full_upgraded(conn, locate(clean).schema, found.meta)
    yield FullBackend(conn, locate(clean).schema)


def close_all() -> None:
    """关闭进程内缓存的 lite 后端（测试与停机用；full 无自持连接可关）。"""
    for backend in _lite_cache.values():
        backend.close()
    _lite_cache.clear()


__all__ = ["close_all", "library_id_for", "open_library"]
