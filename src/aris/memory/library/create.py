"""新建记忆库：lite 建文件、full 建 schema（S10 T16 / T20 补口）。

库的物理位置由 `library_id` 推导（`layout.py`），这里负责把它真正初始化：
结构迁移到最新 + 写 `memory_library` 自描述行。

- **lite**：`<data>/memory/libraries/<id>.sqlite`，不绑 embedding；
- **full**：PG schema `mem_<id12>`，绑定当前 embedding 模型身份与维度
  （维度从 `inference.embed.identity` 读，不写死）。

失败时尽量清掉半成品（lite 删文件、full 删 schema），不留脏库。
"""

from __future__ import annotations

import uuid
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from aris.core.bus.inference.embed import EmbeddingIdentity
from aris.core.bus.inference.embed import identity as bus_inference_embed_identity
from aris.core.bus.store import connect as bus_store_connect

from ..migrations import MigrationContext
from . import upgrade
from .layout import schema_name, sqlite_path
from .meta import BACKEND_FULL, BACKEND_LITE

# 对外只认这两种写法（与 CLI convert 一致）
BACKENDS = ("memory", "memory-lite")
_ALIASES = {
    "memory": BACKEND_FULL,
    "full": BACKEND_FULL,
    "memory-lite": BACKEND_LITE,
    "lite": BACKEND_LITE,
}


def _normalize_backend(value: str) -> str:
    backend = _ALIASES.get((value or "").strip().lower())
    if backend is None:
        raise ValueError(f"未知后端 {value!r}（可选：memory / memory-lite）")
    return backend


def _embedding_identity() -> EmbeddingIdentity:
    """当前 embedding 模型身份；没装配 inference 时明确报错（不猜维度）。"""

    if not bus_inference_embed_identity.bound:
        raise RuntimeError("无法确定 embedding 模型身份：inference 模块未装配")
    identity = bus_inference_embed_identity() or {}
    if int(identity.get("dimension") or 0) <= 0:
        raise RuntimeError("embedding 模型没有可用维度")
    return identity


def _create_lite(library_id: str, name: str) -> None:
    from ..backends.lite import LiteBackend

    path = sqlite_path(library_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    backend = LiteBackend(path)
    try:
        upgrade.run(backend._conn, MigrationContext(backend=BACKEND_LITE, embedding_dim=0))
        now = datetime.now(UTC).isoformat()
        backend._conn.execute(
            "INSERT INTO memory_library (library_id, name, backend, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (library_id, name, BACKEND_LITE, now, now),
        )
        backend._conn.commit()
    except Exception:
        backend.close()
        path.unlink(missing_ok=True)
        raise
    else:
        backend.close()


def _create_full(library_id: str, name: str, conn: Any) -> None:
    identity = _embedding_identity()
    schema = schema_name(library_id)
    try:
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        upgrade.run(
            conn,
            MigrationContext(
                backend=BACKEND_FULL,
                embedding_dim=int(identity["dimension"]),
                schema=schema,
            ),
        )
        conn.execute(
            f'INSERT INTO "{schema}".memory_library'
            " (library_id, name, backend, embedding_provider, embedding_model,"
            "  embedding_revision, embedding_dim) VALUES (%s::uuid, %s, %s, %s, %s, %s, %s)",
            (
                library_id,
                name,
                BACKEND_FULL,
                identity.get("provider") or "",
                identity.get("model") or "",
                identity.get("revision") or "",
                int(identity["dimension"]),
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        with suppress(Exception):
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            conn.commit()
        raise


def create_library(name: str, backend: str = "memory-lite", *, conn: Any = None) -> dict[str, Any]:
    """新建一个空记忆库，返回 `{library_id, name, backend}`。"""
    backend_name = _normalize_backend(backend)
    clean = (name or "").strip() or "未命名记忆库"
    library_id = str(uuid.uuid4())
    if backend_name == BACKEND_LITE:
        _create_lite(library_id, clean)
    else:
        if conn is None:
            raise ValueError("full 记忆库需要 PostgreSQL 连接")
        _create_full(library_id, clean, conn)
    logger.info(f"记忆库已创建：{library_id}（{backend_name}，{clean}）")
    return {"library_id": library_id, "name": clean, "backend": backend_name}


def create_library_service(name: str, backend: str = "memory-lite") -> dict[str, Any]:
    """总线服务 `memory.libraries.create`：full 时自己借连接，lite 不碰 PG。"""
    if _normalize_backend(backend) == BACKEND_FULL:
        with bus_store_connect() as conn:
            return create_library(name, backend, conn=conn)
    return create_library(name, backend)


__all__ = ["BACKENDS", "create_library", "create_library_service"]
