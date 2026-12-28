"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def install(
    backend: str, *, variant: str | None = None, version: str | None = None, force: bool = False
) -> JsonObject:
    """总线服务 `inference.runtime.install`：装一个推理后端（幂等、蓝绿切换）。"""
    raise NotImplementedError


@service
def list() -> builtins.list[JsonObject]:
    """总线服务 `inference.runtime.list`：已安装的运行时三层清单。"""
    raise NotImplementedError


@service
def remove(backend: str, *, variant: str | None = None) -> builtins.list[str]:
    """总线服务 `inference.runtime.remove`：卸载后端 × 变体的全部版本。"""
    raise NotImplementedError


__all__ = [
    "install",
    "list",
    "remove",
]
