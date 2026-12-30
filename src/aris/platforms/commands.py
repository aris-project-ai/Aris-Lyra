"""消息平台自己的 /# 指令表与帮助文本。

通用控制动作委托 `chat.submit.control_reply`；平台专属指令与帮助在这里，
不带 TUI 的终端交互提示，也不复用 TUI 的 /#clear /#quit /#exit。
"""

from __future__ import annotations

from ..i18n import t

PLATFORM_COMMANDS: tuple[tuple[str, str], ...] = (
    ("/#help", "cli.chat.cmd.help"),
    ("/#new-s", "cli.chat.cmd.new_s"),
    ("/#new", "cli.chat.cmd.new"),
    ("/#model", "cli.chat.cmd.model"),
)


def platform_command_help() -> str:
    """平台帮助：只列平台指令，无 TUI 键位。"""
    rows = "\n".join(f"  {name:<10} {t(key)}" for name, key in PLATFORM_COMMANDS)
    return t("cli.chat.help.title") + rows


def dispatch_platform_command(cid: str, name: str, arg: str = "") -> str | None:
    """平台 /# 入口：返回直答文本；未命中返回 None（剥前缀当普通消息）。"""
    if name == "help":
        return platform_command_help()
    from ..chat.submit import control_reply

    return control_reply(cid, name, arg)
