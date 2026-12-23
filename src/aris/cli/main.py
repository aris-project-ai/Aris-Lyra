"""CLI 主入口（aris = aris.cli:main）。

用户可见文案一律走 `aris.i18n.t()`；日志消息不翻，仍用 loguru。
"""

from __future__ import annotations

import sys

from aris.core import ServiceMissing
from aris.i18n import set_locale, t
from aris.infra.logging import setup_logging
from aris.infra.settings import get_settings

from .commands.db import _extract_psql_passthrough
from .parser import build_parser


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口。"""
    set_locale()
    parser, parsers = build_parser()

    # `db psql` 之后的参数不参与 argparse（-c 这类选项会被误判），解析前先摘出
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parse_argv, psql_args = _extract_psql_passthrough(raw_argv)
    args = parser.parse_args(parse_argv)
    if psql_args:
        args.psql_args = psql_args
    # 密钥覆盖只传路径（不传值）；必须在任何配置 / 模块加载之前设好
    if args.secrets_overlay:
        from pathlib import Path

        from aris.infra.settings import set_secrets_overlay

        overlay = Path(args.secrets_overlay).expanduser()
        if not overlay.is_file():
            print(t("cli.secrets_overlay_missing", path=overlay))
            return 2
        set_secrets_overlay(overlay)
    settings = get_settings()
    # doctor / db / store / knowledge / serve / web 是环境与运维命令，始终显示 INFO
    # 级别——serve 的启动清单本身就是输出，web 的监听地址也要看得见
    ops_commands = (
        "doctor",
        "db",
        "store",
        "knowledge",
        "serve",
        "web",
        "tools",
        "services",
        "backup",
        "inference",
    )
    console_level = "INFO" if (args.verbose or args.command in ops_commands) else None
    # chat 命令默认不向控制台输出日志——全屏 TUI 由 prompt_toolkit 接管终端，
    # loguru 直接写 stderr 会破坏渲染（spinner 残留、界面错位）；日志仍写文件。
    # --verbose 可强制开启，用于联调排查。
    console = not (args.command in ("tui", "chat") and not args.verbose)
    setup_logging(
        settings.log_level,
        settings.data_dir,
        console=console,
        console_level=console_level,
    )

    if args.command is None:
        parser.print_help()
        return 0

    # 注册模块级总线服务（各模块在 import 时自注册；此处只挂轻量模块）
    # v0.4.4 W3：按 modules.toml 开关，关闭的模块不 import（注册即 import）
    import importlib

    from aris.infra.modules import load_modules, resolve_modules

    _state = resolve_modules(load_modules())
    for _name, _import_path in _state.import_paths():
        if _name in {"store", "knowledge", "backup", "inference"}:
            _module = importlib.import_module(_import_path)
            _register = getattr(_module, "register", None)
            if callable(_register):
                _register()

    sub_attr = {
        "llm": "llm_command",
        "db": "db_command",
        "store": "store_command",
        "knowledge": "knowledge_command",
        "tools": "tools_command",
        "services": "services_command",
        "backup": "backup_command",
        "inference": "inference_command",
    }
    for name, attr in sub_attr.items():
        if args.command == name and getattr(args, attr, None) is None:
            parsers[name].print_help()
            return 0

    try:
        return args.func(args)
    except ServiceMissing as exc:
        # 装配 bug / 拼错：给可读错误 + 非零退出，不裸 traceback
        print(t("cli.common.service_missing", error=exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
