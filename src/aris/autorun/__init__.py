"""autorun 模块（定时与主动任务，§4.11）：PG 单表数据层。

调度器 / 门控 / agent 工具随 T4 / T5 接线；本模块为可关模块，
迁移与服务绑定统一收在 register()（AGENTS §6）。
"""

from __future__ import annotations

from aris.service.store import connect as bus_store_connect
from aris.service.store import ready as bus_store_ready

from .conf import AutorunConfig, get_autorun_config, resolve_timezone
from .migrations import MIGRATIONS, register_migrations
from .store import AutorunError

REQUIRED_SERVICES: tuple[object, ...] = (bus_store_connect, bus_store_ready)


def register() -> None:
    """模块级注册（serve.assemble 按模块开关显式调用）。"""
    register_migrations()


__all__ = [
    "MIGRATIONS",
    "REQUIRED_SERVICES",
    "AutorunConfig",
    "AutorunError",
    "get_autorun_config",
    "register",
    "resolve_timezone",
]
