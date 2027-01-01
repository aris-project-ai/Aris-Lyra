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


@service
def tasks_list(*, cid: str | None = None, enabled: bool | None = None) -> list[JsonObject]:
    """列任务（按角色 / 开关筛选；CLI 与 S12 任务页共用）。"""
    raise NotImplementedError


@service
def tasks_add(
    cid: str,
    name: str,
    trigger_type: str,
    trigger_expr: str,
    *,
    prompt: str,
    gate: str = "auto",
    timezone: str = "",
    created_by: str = "cli",
) -> JsonObject:
    """新建一条 agent 任务（唯一任务类型；返回任务行）。"""
    raise NotImplementedError


@service
def tasks_enable(task_id: str, enabled: bool) -> JsonObject:
    """开关一条任务（返回更新后的行）。"""
    raise NotImplementedError


@service
def tasks_run(task_id: str) -> JsonObject:
    """立即执行一次（与到期同路径，写 next_run_at / last_error）。"""
    raise NotImplementedError


@service
def tasks_rm(task_id: str) -> bool:
    """删除一条任务。"""
    raise NotImplementedError


__all__ = [
    "start",
    "status",
    "stop",
    "tasks_add",
    "tasks_enable",
    "tasks_list",
    "tasks_rm",
    "tasks_run",
]
