"""对话指令：解析与帮助文本。

所有以 / 开头的对话指令集中在这里定义，TUI 与非 TUI 回退共用。
parse_command 返回结构化 ParsedCommand，由调用方（ChatSession.run_command）
统一分发执行。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..i18n import t

# 指令名 -> 说明 key（按展示顺序）
COMMANDS: tuple[tuple[str, str], ...] = (
    ("/#help", "cli.chat.cmd.help"),
    ("/#clear", "cli.chat.cmd.clear"),
    ("/#new", "cli.chat.cmd.new"),
    ("/#new-s", "cli.chat.cmd.new_s"),
    ("/#model", "cli.chat.cmd.model"),
    ("/#quit", "cli.chat.cmd.quit"),
    ("/#exit", "cli.chat.cmd.exit"),
)

# 提示符（与 TUI / 回退模式一致）
PROMPT_USER = t("cli.chat.prompt_user")
PROMPT_ARIS = t("cli.chat.prefix")


def command_help() -> str:
    """可用指令帮助（按当前语言渲染）。"""
    rows = "\n".join(f"  {name:<10} {t(key)}" for name, key in COMMANDS)
    return t("cli.chat.help.title") + rows + t("cli.chat.help.interaction")


# 兼容旧调用点（chat/__init__ 曾导出常量）——按当前语言渲染一次
COMMAND_HELP = command_help()


@dataclass(frozen=True)
class ParsedCommand:
    """解析结果：指令名（不含 / 前缀，小写）+ 可选参数。"""

    name: str
    arg: str = ""


def parse_command(text: str) -> ParsedCommand | None:
    """解析对话指令；输入不是指令时返回 None。

    TUI 与平台统一用 `/#` 前缀：`/#help`、`/#new-s` 等。解析时剥掉 `/#`。
    """
    stripped = text.strip()
    if not stripped.startswith("/#"):
        return None
    parts = stripped.split(maxsplit=1)
    name = parts[0][2:].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    return ParsedCommand(name=name, arg=arg)
