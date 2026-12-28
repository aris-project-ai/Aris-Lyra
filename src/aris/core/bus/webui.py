"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def probe() -> JsonObject:
    """总线服务：WebUI 启动探针（只读，不创建应用、不占端口）。"""
    raise NotImplementedError


@service
def start(host: str | None = None, port: int | None = None) -> str:
    """总线服务：启动 WebUI 管理后台（**阻塞**，`aris web` 与 `aris serve` 共用）。"""
    raise NotImplementedError


__all__ = [
    "probe",
    "start",
]
