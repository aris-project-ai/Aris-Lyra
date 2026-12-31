"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from aris.core.bus import service

if TYPE_CHECKING:
    from aris.service.types import JsonObject, JsonValue


class PlatformAccountInfo(TypedDict):
    """`platforms.accounts` 的账号只读视图。"""

    id: str
    cid: str
    type: str
    name: str
    enabled: bool


@service
def accounts() -> list[PlatformAccountInfo]:
    """`platforms.accounts`:已配置账号的只读视图(id / cid / 类型 / 开关)。"""
    raise NotImplementedError


@service
def send(target: str, text: str, **kwargs: JsonValue) -> JsonObject:
    raise NotImplementedError


@service
def start(only: list[str] | None = None) -> None:
    raise NotImplementedError


@service
def status() -> list[JsonObject]:
    raise NotImplementedError


@service
def login_start(account: str) -> JsonObject:
    """发起微信 ClawBot 扫码登录（二维码与安全状态视图）。"""
    raise NotImplementedError


@service
def login_poll(account: str) -> JsonObject:
    """轮询一次扫码登录状态；confirmed 时持久化凭据。"""
    raise NotImplementedError


@service
def login_verify(account: str, code: str) -> JsonObject:
    """提交手机数字验证码（下一次轮询携带）。"""
    raise NotImplementedError


@service
def stop() -> None:
    raise NotImplementedError


__all__ = [
    "PlatformAccountInfo",
    "accounts",
    "login_poll",
    "login_start",
    "login_verify",
    "send",
    "start",
    "status",
    "stop",
]
