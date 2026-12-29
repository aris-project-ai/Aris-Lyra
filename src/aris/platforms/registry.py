"""type → 适配器工厂（惰性 import：没启用 Matrix 就不 import nio）。

manager 实际调用的适配器面比 contract.Adapter 更宽（回调注入 / owner loop /
异步 login）；`RuntimeAdapter` 按 manager 的使用面声明协议。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Protocol

from .aliases import RuntimeChat
from .config import PlatformAccount
from .contract import Inbound, Outbound, SendResult


class RuntimeAdapter(Protocol):
    """manager 持有的适配器运行面（实现方提供；nio 类型不越出适配器目录）。"""

    def set_inbound_callback(self, callback: Callable[[Inbound], None]) -> None: ...

    def set_rooms_callback(self, callback: Callable[[str, list[RuntimeChat]], None]) -> None: ...

    async def login(self) -> None: ...

    def bind_loop(self, loop: asyncio.AbstractEventLoop | None) -> None: ...

    def start_sync(self, loop: asyncio.AbstractEventLoop | None) -> None: ...

    def stop_sync(self, timeout_s: float = 10.0) -> None: ...

    def send(
        self, outbound: Outbound, loop: asyncio.AbstractEventLoop | None = None
    ) -> SendResult: ...


def create_adapter(account: PlatformAccount) -> RuntimeAdapter:
    """按账号 type 创建适配器实例（未知 type = 配置错误）。"""
    acc_type = getattr(account, "type", "")
    if acc_type == "matrix":
        from .adapters.matrix import ADAPTER

        return ADAPTER(account)
    if acc_type == "weixin_clawbot":
        from .adapters.weixin_clawbot.adapter import WeixinClawbotAdapter

        return WeixinClawbotAdapter(account)
    raise ValueError(f"未知平台类型：{acc_type}")


__all__ = ["create_adapter"]
