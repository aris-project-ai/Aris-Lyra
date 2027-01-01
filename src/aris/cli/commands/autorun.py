"""autorun 定时任务命令域（§4.11；CLI 能力 ≥ WebUI）。"""

from __future__ import annotations

import argparse
import datetime

from aris.i18n import t
from aris.service.autorun import status as autorun_status
from aris.service.autorun import (
    tasks_add,
    tasks_enable,
    tasks_list,
    tasks_rm,
    tasks_run,
)
from aris.store.migrate import MigrationError


def _fmt_time(value: object) -> str:
    if isinstance(value, datetime.datetime):
        return value.astimezone().strftime("%Y-%m-%d %H:%M")
    return "-"


def _cmd_autorun(args: argparse.Namespace) -> int:
    from aris.serve import assemble

    assemble()  # 幂等；注册 autorun 等模块的总线服务
    command = getattr(args, "autorun_command", None) or "list"
    try:
        if command == "list":
            enabled = None if args.enabled is None else args.enabled == "true"
            items = tasks_list(cid=args.cid or None, enabled=enabled)
            state = autorun_status() if autorun_status.bound else {}
            print(
                t(
                    "cli.autorun.list_header",
                    count=len(items),
                    started=state.get("started", False),
                )
            )
            for item in items:
                print(
                    t(
                        "cli.autorun.list_row",
                        id=item["id"],
                        name=item["name"],
                        cid=item["cid"],
                        trigger=f"{item['trigger_type']}:{item['trigger_expr']}",
                        next=_fmt_time(item.get("next_run_at")),
                        status=item["status"],
                        gate=item["gate"],
                        enabled=item["enabled"],
                    )
                )
            return 0

        if command == "add":
            task = tasks_add(
                args.cid,
                args.name,
                args.trigger_type,
                args.trigger_expr,
                prompt=args.prompt,
                gate=args.gate,
                timezone=args.timezone,
            )
            print(t("cli.autorun.added", id=task["id"], name=task["name"]))
            return 0

        if command in ("enable", "disable"):
            task = tasks_enable(args.task_id, command == "enable")
            print(t("cli.autorun.toggled", id=task["id"], enabled=task["enabled"]))
            return 0

        if command == "run":
            task = tasks_run(args.task_id)
            print(
                t(
                    "cli.autorun.ran",
                    id=task["id"],
                    status=task["status"],
                    error=task.get("last_error") or "-",
                )
            )
            return 0 if task["status"] != "failed" else 1

        if command == "rm":
            ok = tasks_rm(args.task_id)
            if not ok:
                print(t("cli.autorun.not_found", id=args.task_id))
                return 1
            print(t("cli.autorun.removed", id=args.task_id))
            return 0
    except (RuntimeError, MigrationError) as exc:
        print(t("cli.autorun.error", error=exc))
        return 1

    print(t("common.unknown_subcommand", command="autorun", value=command))
    return 2
