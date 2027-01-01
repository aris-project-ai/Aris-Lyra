"""autorun 的 agent 工具（§4.11）：task_create / task_list / task_cancel。

只能操作本 cid 下、由 agent 创建的任务；v1 只有 agent 任务（basic 延后 v1.x）；
每 cid 任务数上限由数据层守（autorun.toml max_tasks_per_cid）。
"""

from __future__ import annotations

import json
from typing import Any

from aris.core.tools import ToolContext, ToolResult, ToolSpec

from . import store as autorun_store


def build_ai_tools() -> list[ToolSpec]:
    """构造三个 agent 工具的声明（装配期廉价，不连库）。"""

    def _cid(ctx: ToolContext | None) -> str:
        return str((ctx or ToolContext()).cid or "")

    def _task_create(
        name: str = "",
        trigger_type: str = "",
        trigger_expr: str = "",
        prompt: str = "",
        gate: str = "auto",
        timezone: str = "",
        _context: ToolContext | None = None,
    ) -> ToolResult:
        cid = _cid(_context)
        if not cid:
            return ToolResult(
                ok=False, content="[无法确定当前角色 cid]", error_code="bad_arguments"
            )
        try:
            task = autorun_store.create_task(
                cid=cid,
                name=name,
                trigger_type=trigger_type,
                trigger_expr=trigger_expr,
                payload={"prompt": prompt or name},
                gate=gate,
                timezone=timezone,
                created_by="agent",
            )
        except autorun_store.AutorunError as exc:
            return ToolResult(ok=False, content=f"[创建任务失败：{exc}]", error_code="tool_error")
        return ToolResult(
            ok=True,
            content=json.dumps(
                {
                    "id": task["id"],
                    "name": task["name"],
                    "kind": task["kind"],
                    "gate": task["gate"],
                },
                ensure_ascii=False,
            ),
        )

    def _task_list(_context: ToolContext | None = None) -> ToolResult:
        cid = _cid(_context)
        if not cid:
            return ToolResult(
                ok=False, content="[无法确定当前角色 cid]", error_code="bad_arguments"
            )
        tasks = autorun_store.list_tasks(cid=cid, created_by="agent")
        brief = [
            {
                "id": t["id"],
                "name": t["name"],
                "trigger_type": t["trigger_type"],
                "trigger_expr": t["trigger_expr"],
                "gate": t["gate"],
                "enabled": t["enabled"],
                "status": t["status"],
                "next_run_at": t["next_run_at"].isoformat() if t.get("next_run_at") else None,
            }
            for t in tasks
        ]
        return ToolResult(ok=True, content=json.dumps(brief, ensure_ascii=False))

    def _task_cancel(task_id: str = "", _context: ToolContext | None = None) -> ToolResult:
        cid = _cid(_context)
        task = autorun_store.get_task(task_id) if task_id else None
        if task is None or task.get("cid") != cid or task.get("created_by") != "agent":
            return ToolResult(
                ok=False,
                content="[只能取消本角色由 agent 创建的任务]",
                error_code="bad_arguments",
            )
        autorun_store.delete_task(task["id"])
        return ToolResult(ok=True, content=f"已取消任务 {task['id']}（{task['name']}）")

    def _params(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": required}

    return [
        ToolSpec(
            name="task_create",
            description="为当前角色创建一条定时任务（only agent tasks; created_by=agent）。",
            parameters=_params(
                {
                    "name": {"type": "string", "description": "任务显示名"},
                    "trigger_type": {
                        "type": "string",
                        "enum": ["once", "interval", "cron"],
                        "description": (
                            "once=ISO8601 时间点；interval=秒数；"
                            "cron=五段表达式（星期用 MON/TUE/… 或 0/7=周日）"
                        ),
                    },
                    "trigger_expr": {"type": "string", "description": "触发表达式"},
                    "prompt": {"type": "string", "description": "到期注入会话的任务内容"},
                    "gate": {
                        "type": "string",
                        "enum": ["never", "auto", "always"],
                        "description": "决策门控档位，默认 auto",
                    },
                    "timezone": {"type": "string", "description": "IANA 时区，留空走全局配置"},
                },
                ["name", "trigger_type", "trigger_expr", "prompt"],
            ),
            fn=_task_create,
            owner="autorun",
            needs_context=True,
        ),
        ToolSpec(
            name="task_list",
            description="列出当前角色由 agent 创建的定时任务。",
            parameters=_params({}, []),
            fn=_task_list,
            owner="autorun",
            needs_context=True,
            read_only=True,
        ),
        ToolSpec(
            name="task_cancel",
            description="取消当前角色由 agent 创建的一条定时任务。",
            parameters=_params(
                {"task_id": {"type": "string", "description": "任务 id"}}, ["task_id"]
            ),
            fn=_task_cancel,
            owner="autorun",
            needs_context=True,
        ),
    ]


__all__ = ["build_ai_tools"]
