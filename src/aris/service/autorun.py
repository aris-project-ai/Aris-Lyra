"""autorun 契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aris.core.bus import service

if TYPE_CHECKING:
    from aris.service.types import JsonObject


@service
def start() -> int:
    """启动调度器并按 PG 单表重建触发器；返回重建任务数。"""
    raise NotImplementedError


@service
def stop() -> None:
    """停调度器（幂等，serve 收尾调用）。"""
    raise NotImplementedError


@service
def status() -> JsonObject:
    """调度器运行状态（只读事实）。"""
    raise NotImplementedError


__all__ = ["start", "status", "stop"]
