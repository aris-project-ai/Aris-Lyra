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

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .manager import PlatformsManager

from loguru import logger

from aris.service.behavior.tools.platforms import ai_tools as bus_behavior_tools_platforms_ai_tools
from aris.service.platforms import PlatformAccountInfo
from aris.service.platforms import accounts as bus_platforms_accounts
from aris.service.platforms import login_poll as bus_platforms_login_poll
from aris.service.platforms import login_start as bus_platforms_login_start
from aris.service.platforms import login_verify as bus_platforms_login_verify
from aris.service.platforms import send as bus_platforms_send
from aris.service.platforms import start as bus_platforms_start
from aris.service.platforms import status as bus_platforms_status
from aris.service.platforms import stop as bus_platforms_stop


def _login_start(account: str) -> dict:
    """发起微信扫码登录（异步协议客户端经 asyncio.run 驱动）。"""
    from .login_service import start_login

    return asyncio.run(start_login(account))


def _login_poll(account: str) -> dict:
    """轮询一次扫码状态。"""
    from .login_service import poll_login

    return asyncio.run(poll_login(account))


def _login_verify(account: str, code: str) -> dict:
    """提交数字验证码。"""
    from .login_service import submit_code

    return submit_code(account, code)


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


def _stop_factory(manager: PlatformsManager) -> Callable[[], None]:
    """platforms.stop：先停账号再停决策攒批 worker（SERVE §5 收尾顺序）。"""
    from .decision import stop_batcher

    def _stop() -> None:
        manager.stop()
        stop_batcher()

    return _stop


def register() -> None:
    """模块级注册（可关模块；serve.assemble 按开关显式调用）。"""
    from .decision import subscribe_freeze
    from .manager import PlatformsManager
    from .migrations import register_migrations

    register_migrations()  # 入站去重表（§4.4）
    subscribe_freeze()  # system.freeze / thaw：决策判定暂停屏障

    manager = PlatformsManager()
    bus_platforms_start.bind(manager.start)
    bus_platforms_stop.bind(_stop_factory(manager))
    bus_platforms_status.bind(manager.status)
    bus_platforms_send.bind(manager.send)
    bus_behavior_tools_platforms_ai_tools.bind(manager.tool_specs)
    bus_platforms_accounts.bind(_accounts)
    bus_platforms_login_start.bind(_login_start)
    bus_platforms_login_poll.bind(_login_poll)
    bus_platforms_login_verify.bind(_login_verify)
    logger.debug("模块已装配：platforms")


__all__ = ["register"]
