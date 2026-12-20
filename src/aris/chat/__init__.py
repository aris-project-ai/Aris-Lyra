"""chat 模块 —— 文字对话。

对外暴露：
- ChatSession：多轮对话会话（内存历史 + 流式 + 对话日志落盘）
- ChatTUI：全屏终端交互界面（TUI）
- 指令相关：COMMAND_HELP、parse_command

人设不再从这里转引：M2 起人设按 `cid` 从 `<data>/characters/` 取，
经总线 `character.system_prompt(cid)` 拿（不再直引 character 模块常量）。
"""

from . import migrations  # noqa: F401  —— 登记建表迁移（chat 非可关模块，import 即登记）
from .commands import COMMAND_HELP, command_help, parse_command
from .session import ChatSession
from .tui import ChatTUI


def register() -> None:
    """注册 chat 的总线服务（serve.assemble 显式调用；chat 非可关模块）。"""
    from . import history

    history.register()
    from .submit import register as _register_services

    _register_services()


__all__ = [
    "COMMAND_HELP",
    "ChatSession",
    "ChatTUI",
    "command_help",
    "parse_command",
    "register",
]
