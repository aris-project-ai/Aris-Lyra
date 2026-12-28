"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject, JsonValue

from aris.core.bus import service


@service
def create(**kwargs: JsonValue) -> JsonObject:
    """总线服务：打一份备份（参数同 `create_backup`）；返回可 JSON 化的摘要。"""
    raise NotImplementedError


@service
def delete(path: str) -> bool:
    """总线服务：删除备份。"""
    raise NotImplementedError


@service
def dir() -> str:
    """总线服务：备份目录路径。"""
    raise NotImplementedError


@service
def list() -> builtins.list[JsonObject]:
    """总线服务：列出备份（JSON 化，给 CLI / WebUI 共用）。"""
    raise NotImplementedError


@service
def restore(path: str, **kwargs: JsonValue) -> JsonObject:
    """总线服务：从备份恢复；返回摘要。"""
    raise NotImplementedError


@service
def restore_snapshot(library_id: str, package: str) -> JsonObject:
    """总线服务：用快照恢复记忆库（危险；要求应用已停止）。"""
    raise NotImplementedError


@service
def snapshot(library_id: str, notes: str = "") -> JsonObject:
    """总线服务：给单个记忆库打快照（部分备份）。"""
    raise NotImplementedError


@service
def snapshots(library_id: str | None = None) -> builtins.list[JsonObject]:
    """总线服务：列记忆库快照。"""
    raise NotImplementedError


@service
def verify(path: str) -> builtins.list[str]:
    """总线服务：校验备份，返回警告列表。"""
    raise NotImplementedError


__all__ = [
    "create",
    "delete",
    "dir",
    "list",
    "restore",
    "restore_snapshot",
    "snapshot",
    "snapshots",
    "verify",
]
