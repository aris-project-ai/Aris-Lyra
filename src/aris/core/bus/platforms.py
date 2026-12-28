"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject, JsonValue

from aris.core.bus import service


@service
def accounts() -> list[JsonObject]:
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
def stop() -> None:
    raise NotImplementedError


__all__ = [
    "accounts",
    "send",
    "start",
    "status",
    "stop",
]
