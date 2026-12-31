"""TUI（调试手段）自己的 /# 指令表、帮助与终端提示符。

仅 TUI 与终端回退 REPL 使用：/#clear、/#quit、/#exit 与终端交互提示在这里，
不进入 chat 本体、消息平台或 WebChat。
"""

from __future__ import annotations

from ..i18n import t

TUI_COMMANDS: tuple[tuple[str, str], ...] = (
    ("/#help", "cli.chat.cmd.help"),
    ("/#clear", "cli.chat.cmd.clear"),
    ("/#new", "cli.chat.cmd.new"),
    ("/#new-s", "cli.chat.cmd.new_s"),
    ("/#model", "cli.chat.cmd.model"),
    ("/#quit", "cli.chat.cmd.quit"),
    ("/#exit", "cli.chat.cmd.exit"),
)

# TUI 专属指令（不进入通用控制项）
TUI_EXTRA_COMMANDS = frozenset({"clear", "quit", "exit"})

PROMPT_USER = t("cli.chat.prompt_user")
PROMPT_ARIS = t("cli.chat.prefix")


def tui_command_help() -> str:
    """TUI 帮助：含终端交互提示。"""
    rows = "\n".join(f"  {name:<10} {t(key)}" for name, key in TUI_COMMANDS)
    return t("cli.chat.help.title") + rows + t("cli.chat.help.interaction")
