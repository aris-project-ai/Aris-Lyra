"""消息平台自己的 /# 指令表、帮助与入口。

通用控制动作经 `chat.control_reply` 契约调用；平台专属指令与帮助在这里，
不带 TUI 的终端交互提示，也不复用 TUI 的 /#clear /#quit /#exit。
"""

from __future__ import annotations

from ..i18n import t
from ..service.chat import control_reply as bus_chat_control_reply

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
    return bus_chat_control_reply(cid, name, arg)
