"""记忆库的元信息：`memory_library` 单行自描述（`MEMORY.md` §1.1 / §10）。

**不设全局注册表**（2026-11-07 定，方案 A）：每个库内部一张单行表，库自己说自己是什么。
避免「注册表与实际库不一致」这第二个真相源。

**不存的字段**（存了就是缓存，会漂移）：

- `initialized`：启动时探测（能打开 + `memory_library` 与核心表齐 = 已初始化）；
- `cid` 绑定：绑定写在 `character.toml`，库不反向认识角色；
- 大小 / 条数 / embedding 是否可用：全部现算；
- `description` / `last_used_at`（YAGNI）：库列表按 `created_at` 排就够。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

# 后端标识（存进 memory_library.backend）
BACKEND_FULL = "full"
BACKEND_LITE = "lite"
BACKENDS = (BACKEND_FULL, BACKEND_LITE)

TABLE = "memory_library"
MIGRATIONS_TABLE = "memory_migrations"


class LibraryError(RuntimeError):
    """记忆库元信息相关错误（库不存在 / 后端非法 / 版本不一致）。"""


@dataclass(frozen=True)
class LibraryMeta:
    """一个记忆库的自我描述（`memory_library` 的一行）。"""

    library_id: str
    name: str
    backend: str
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_revision: str | None = None
    embedding_dim: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def is_full(self) -> bool:
        return self.backend == BACKEND_FULL

    @property
    def is_lite(self) -> bool:
        return self.backend == BACKEND_LITE

    def identity(self) -> tuple[str, str, str] | None:
        """embedding 身份三元组（full 才有；lite 返回 None）。

        **同维度不同模型也不可互换**（`MEMORY.md` §12.1）：向量空间由模型 / 版本 /
        量化 / 训练数据决定，混用会静默变差。
        """
        if not self.is_full or not (self.embedding_provider and self.embedding_model):
            return None
        return (
            self.embedding_provider,
            self.embedding_model,
            self.embedding_revision or "",
        )

    def label(self) -> str:
        """人类可读标签（界面与日志用）。"""
        if self.is_lite:
            return f"{self.name}（lite）"
        dim = f"{self.embedding_dim} 维" if self.embedding_dim else "维度未知"
        model = self.embedding_model or "未绑定模型"
        return f"{self.name}（{model}，{dim}）"


def _as_datetime(value: object) -> datetime | None:
    """lite 的时间列是 ISO8601 TEXT，full 是 timestamptz；统一成 datetime。"""
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def row_to_meta(row: dict[str, Any]) -> LibraryMeta:
    """把查询出来的一行转成 `LibraryMeta`（列名与 DDL 一致）。"""
    return LibraryMeta(
        library_id=str(row["library_id"]),
        name=str(row["name"]),
        backend=str(row["backend"]),
        embedding_provider=row.get("embedding_provider"),
        embedding_model=row.get("embedding_model"),
        embedding_revision=row.get("embedding_revision"),
        embedding_dim=row.get("embedding_dim"),
        created_at=_as_datetime(row.get("created_at")),
        updated_at=_as_datetime(row.get("updated_at")),
    )


__all__ = [
    "BACKENDS",
    "BACKEND_FULL",
    "BACKEND_LITE",
    "MIGRATIONS_TABLE",
    "TABLE",
    "LibraryError",
    "LibraryMeta",
    "row_to_meta",
]
