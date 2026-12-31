""" "serve 命令域：全套启动编排入口。"""

from __future__ import annotations

import argparse

from aris.i18n import t


def _split_step_names(raw: str | None) -> list[str] | None:
    """把 `--only a,b` 拆成步骤名列表（去空、去重、保序）。"""
    if not raw:
        return None
    return list(dict.fromkeys(name.strip() for name in raw.split(",") if name.strip()))


def _cmd_serve(args: argparse.Namespace) -> int:
    """一键启动各模块（组装根 / 启动编排；前台运行，Ctrl-C 停止）。"""
    from aris.serve import serve

    try:
        return serve(
            only=_split_step_names(args.only),
            skip=_split_step_names(args.skip),
            dry_run=args.dry_run,
        )
    except ValueError as exc:  # 步骤名写错：直接报错，不猜用户意图
        print(t("cli.serve.error.unknown_step", error=exc))
        return 2
