"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject, JsonValue

from aris.core.bus import service


@service
def cleanup(days: int | None = None) -> JsonObject:
    """清理过期的旧向量库。"""
    raise NotImplementedError


@service
def convert(library_id: str, to_backend: str) -> JsonObject:
    """full ↔ lite 互转（阻塞式，先备份）。"""
    raise NotImplementedError


@service
def migrate(library_id: str | None = None) -> list[JsonObject]:
    """把一个（或全部）记忆库结构升到最新；返回每个库应用了多少条。"""
    raise NotImplementedError


@service
def overview() -> list[JsonObject]:
    """库列表 + 物理位置（WebUI More 页用；PG 不可用时只显示 lite）。"""
    raise NotImplementedError


@service
def rebuild(library_id: str, progress: JsonValue = None) -> JsonObject:
    """换 embedding 影子重建（阻塞，需应用停写）。"""
    raise NotImplementedError


@service
def restore(library_id: str, package: str) -> JsonObject:
    raise NotImplementedError


@service
def retired(library_id: str | None = None) -> list[JsonObject]:
    """列出保留的旧向量库。"""
    raise NotImplementedError


@service
def snapshot(library_id: str, notes: str = "") -> JsonObject:
    """库级快照（部分备份）。"""
    raise NotImplementedError


@service
def snapshots(library_id: str | None = None) -> list[JsonObject]:
    raise NotImplementedError


__all__ = [
    "cleanup",
    "convert",
    "migrate",
    "overview",
    "rebuild",
    "restore",
    "retired",
    "snapshot",
    "snapshots",
]
