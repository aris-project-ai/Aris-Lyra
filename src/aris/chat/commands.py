"""/# 指令本体：只放三端共用的语法解析，不绑定 TUI / WebChat / 平台任何一端。

- 通用控制动作（new-s / new / model）在 `chat.queue.CONTROL_ITEMS` 与 `chat.submit.control_reply`；
- 各端专属指令与帮助文本由端自己实现：TUI → `chat.tui_commands`，
  消息平台 → `platforms.commands`，WebChat → 前端壳（S12）。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ParsedCommand:
    """解析结果：指令名（不含 /# 前缀，小写）+ 可选参数。"""

    name: str
    arg: str = ""


def parse_command(text: str) -> ParsedCommand | None:
    """解析 /# 指令；输入不是指令时返回 None。

    三端统一用 `/#` 前缀，解析时剥掉 `/#`；具体命令表与执行归各端。
    """
    stripped = text.strip()
    if not stripped.startswith("/#"):
        return None
    parts = stripped.split(maxsplit=1)
    name = parts[0][2:].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    return ParsedCommand(name=name, arg=arg)
