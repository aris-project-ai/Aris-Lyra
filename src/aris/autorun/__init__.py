"""autorun 模块（定时与主动任务，§4.11）：PG 单表数据层 + 调度器。

调度器 / 数据层 / 迁移与服务绑定统一收在 register()（AGENTS §6 可关模块）。
"""

from __future__ import annotations

from aris.service.autorun import start as bus_autorun_start
from aris.service.autorun import status as bus_autorun_status
from aris.service.autorun import stop as bus_autorun_stop
from aris.service.chat import submit as bus_chat_submit
from aris.service.store import connect as bus_store_connect
from aris.service.store import ready as bus_store_ready
from aris.service.system import freeze as bus_system_freeze
from aris.service.system import thaw as bus_system_thaw

from .conf import AutorunConfig, get_autorun_config, resolve_timezone
from .migrations import MIGRATIONS, register_migrations
from .scheduler import AutorunScheduler, get_scheduler, reset_scheduler
from .store import AutorunError, list_tasks
from .triggers import TriggerError, normalize_cron

REQUIRED_SERVICES: tuple[object, ...] = (
    bus_store_connect,
    bus_store_ready,
    bus_chat_submit,
)


def _start() -> int:
    return get_scheduler().start()


def _stop() -> None:
    reset_scheduler()


def _status() -> dict:
    sched = get_scheduler()
    return {
        "started": sched._started,
        "frozen": sched._frozen,
        "jobs": len(sched._job_ids),
        "enabled_tasks": len(list_tasks(enabled=True, limit=10000)),
    }


def register() -> None:
    """模块级注册（serve.assemble 按模块开关显式调用）。"""
    register_migrations()
    bus_autorun_start.bind(_start)
    bus_autorun_stop.bind(_stop)
    bus_autorun_status.bind(_status)
    bus_system_freeze.subscribe(lambda reason: get_scheduler().freeze())
    bus_system_thaw.subscribe(lambda reason: get_scheduler().thaw())


__all__ = [
    "MIGRATIONS",
    "REQUIRED_SERVICES",
    "AutorunConfig",
    "AutorunError",
    "AutorunScheduler",
    "TriggerError",
    "get_autorun_config",
    "get_scheduler",
    "normalize_cron",
    "register",
    "reset_scheduler",
    "resolve_timezone",
]
