"""autorun 模块（定时与主动任务，§4.11）：PG 单表数据层 + 调度器。

调度器 / 数据层 / 迁移与服务绑定统一收在 register()（AGENTS §6 可关模块）。
"""

from __future__ import annotations

from aris.service.autorun import start as bus_autorun_start
from aris.service.autorun import status as bus_autorun_status
from aris.service.autorun import stop as bus_autorun_stop
from aris.service.autorun import tasks_add as bus_autorun_tasks_add
from aris.service.autorun import tasks_enable as bus_autorun_tasks_enable
from aris.service.autorun import tasks_list as bus_autorun_tasks_list
from aris.service.autorun import tasks_rm as bus_autorun_tasks_rm
from aris.service.autorun import tasks_run as bus_autorun_tasks_run
from aris.service.behavior.tools.autorun import ai_tools as bus_behavior_tools_autorun_ai_tools
from aris.service.chat import submit as bus_chat_submit
from aris.service.store import connect as bus_store_connect
from aris.service.store import ready as bus_store_ready
from aris.service.system import freeze as bus_system_freeze
from aris.service.system import thaw as bus_system_thaw

from .conf import AutorunConfig, get_autorun_config, resolve_timezone
from .gating import AutorunGateError, build_autorun_state, decide_autorun
from .migrations import MIGRATIONS, register_migrations
from .scheduler import AutorunScheduler, get_scheduler, reset_scheduler
from .store import AutorunError, create_task, delete_task, list_tasks, update_task
from .tools import build_ai_tools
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


def _tasks_list(*, cid: str | None = None, enabled: bool | None = None) -> list[dict]:
    return list_tasks(cid=cid, enabled=enabled)


def _tasks_add(
    cid: str,
    name: str,
    trigger_type: str,
    trigger_expr: str,
    *,
    prompt: str,
    gate: str = "auto",
    timezone: str = "",
    created_by: str = "cli",
) -> dict:
    if created_by not in ("cli", "webui"):
        raise AutorunError(f"非法创建来源：{created_by}")
    task = create_task(
        cid=cid,
        name=name,
        trigger_type=trigger_type,
        trigger_expr=trigger_expr,
        payload={"prompt": prompt},
        gate=gate,
        timezone=timezone,
        created_by=created_by,
    )
    if get_scheduler().is_started:
        get_scheduler().rebuild()
    return task


def _tasks_enable(task_id: str, enabled: bool) -> dict:
    row = update_task(task_id, enabled=enabled)
    if row is None:
        raise AutorunError(f"任务不存在：{task_id}")
    if get_scheduler().is_started:
        get_scheduler().rebuild()
    return row


def _tasks_run(task_id: str) -> dict:
    return get_scheduler().run_now(task_id)


def _tasks_rm(task_id: str) -> bool:
    deleted = delete_task(task_id)
    if deleted and get_scheduler().is_started:
        get_scheduler().rebuild()
    return deleted


def register() -> None:
    """模块级注册（serve.assemble 按模块开关显式调用）。"""
    register_migrations()
    bus_autorun_start.bind(_start)
    bus_autorun_stop.bind(_stop)
    bus_autorun_status.bind(_status)
    bus_autorun_tasks_list.bind(_tasks_list)
    bus_autorun_tasks_add.bind(_tasks_add)
    bus_autorun_tasks_enable.bind(_tasks_enable)
    bus_autorun_tasks_run.bind(_tasks_run)
    bus_autorun_tasks_rm.bind(_tasks_rm)
    bus_behavior_tools_autorun_ai_tools.bind(build_ai_tools)
    get_scheduler().set_gate_hook(decide_autorun)
    bus_system_freeze.subscribe(lambda reason: get_scheduler().freeze())
    bus_system_thaw.subscribe(lambda reason: get_scheduler().thaw())


__all__ = [
    "MIGRATIONS",
    "REQUIRED_SERVICES",
    "AutorunConfig",
    "AutorunError",
    "AutorunGateError",
    "AutorunScheduler",
    "TriggerError",
    "build_autorun_state",
    "decide_autorun",
    "get_autorun_config",
    "get_scheduler",
    "normalize_cron",
    "register",
    "reset_scheduler",
    "resolve_timezone",
]
