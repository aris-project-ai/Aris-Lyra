"""消息平台模块（S9）：Matrix 客户端 + 平台抽象层。

分层（§4.4 适配器目录结构）：顶层是平台无关的 manager / 别名 / 白名单 / 门控，
协议实现统一收在 `adapters/`——加一个平台 = 加一个子目录 + registry 一行。
连接跑在后台 owner 线程的 asyncio loop 上（同 mcp 模式），对外只给同步总线服务。

服务（register 时 provide）：
- `platforms.start` / `platforms.stop` —— serve 步骤调用（optional，账号级隔离）
- `platforms.status` —— WebUI 卡片 / `aris status` 聚合
- `platforms.send` —— send_message 工具内部调用
- `platforms.ai_tools` —— agent 工具声明（`.ai_tools` 契约）：send_message

入站统一 `core.call("chat.submit", inbound)`；平台出站一律经 send_message 工具。
"""

from __future__ import annotations

from loguru import logger

from aris.core.bus.behavior.tools.platforms import ai_tools as bus_behavior_tools_platforms_ai_tools
from aris.core.bus.platforms import PlatformAccountInfo
from aris.core.bus.platforms import accounts as bus_platforms_accounts
from aris.core.bus.platforms import send as bus_platforms_send
from aris.core.bus.platforms import start as bus_platforms_start
from aris.core.bus.platforms import status as bus_platforms_status
from aris.core.bus.platforms import stop as bus_platforms_stop


def _accounts() -> list[PlatformAccountInfo]:
    """`platforms.accounts`:已配置账号的只读视图(id / cid / 类型 / 开关)。

    角色侧用它现算平台绑定(`character.platform_ids`),不存镜像。
    """
    from .config import load_platforms

    return [
        PlatformAccountInfo(
            id=account.id,
            cid=account.cid,
            type=account.type,
            name=account.name,
            enabled=account.enabled,
        )
        for account in load_platforms().accounts
    ]


def register() -> None:
    """模块级注册（可关模块；serve.assemble 按开关显式调用）。"""
    from .manager import PlatformsManager
    from .migrations import register_migrations

    register_migrations()  # 入站去重表（§4.4）

    manager = PlatformsManager()
    bus_platforms_start.bind(manager.start)
    bus_platforms_stop.bind(manager.stop)
    bus_platforms_status.bind(manager.status)
    bus_platforms_send.bind(manager.send)
    bus_behavior_tools_platforms_ai_tools.bind(manager.tool_specs)
    bus_platforms_accounts.bind(_accounts)
    logger.debug("模块已装配：platforms")


__all__ = ["register"]
