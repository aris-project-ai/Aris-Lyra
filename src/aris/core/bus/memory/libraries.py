"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def create(name: str, backend: str = "memory-lite") -> JsonObject:
    """总线服务 `memory.libraries.create`：full 时自己借连接，lite 不碰 PG。"""
    raise NotImplementedError


@service
def list() -> builtins.list[JsonObject]:
    raise NotImplementedError


__all__ = [
    "create",
    "list",
]
