""" "tools / services 命令域：工具与总线服务清单。"""

from __future__ import annotations

import argparse

from aris.i18n import t


def _cmd_tools(args: argparse.Namespace) -> int:
    """tools 命令：list —— agent 工具面清单（registry 全量 + 状态 + 来源）。"""
    import json

    from aris.behavior.runtime import get_runtime
    from aris.serve import assemble

    assemble()
    try:
        runtime = get_runtime()
    except Exception as exc:  # noqa: BLE001 —— 组装降级时给明确报错而非裸 traceback
        print(t("cli.tools.unavailable", error=exc))
        return 1

    items = runtime.registry.items()
    failures = runtime.registry.declaration_failures
    if getattr(args, "json", False):
        payload = [
            {
                "name": tool.definition.name,
                "enabled": tool.enabled,
                "owner": tool.owner or "behavior",
                "description": tool.definition.description,
            }
            for tool in items
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    visible = sum(1 for tool in items if tool.enabled)
    print(
        t(
            "cli.tools.summary",
            total=len(items),
            visible=visible,
            failed=len(failures),
        )
    )
    for tool in items:
        desc = tool.definition.description.replace("\n", " ")
        status = t("cli.tools.status_on") if tool.enabled else t("cli.tools.status_off")
        print(
            t(
                "cli.tools.row",
                name=tool.definition.name,
                status=status,
                owner=tool.owner or "behavior",
                desc=desc[:76],
            )
        )
    for provider, error in failures:
        print(t("cli.tools.declaration_failed", provider=provider, error=error))
    return 0


def _cmd_services(args: argparse.Namespace) -> int:
    """services 命令：list —— 打印全部已注册的 CMCB 总线服务（按模块分组排序）。

    必须先 `assemble()`：多数服务由模块 import / 引擎构造时自注册，只 import
    `aris.core` 会看到一张残缺的表（实测 28 vs 装配后 57）。
    """
    from aris.core.bus import services
    from aris.serve import assemble

    assemble()
    names = sorted(info.path for info in services() if info.bound)
    print(t("cli.services.summary", count=len(names)))
    for name in names:
        prefix = name.split(".", 1)[0]
        print(t("cli.services.row", prefix=prefix, name=name))
    return 0
