"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

    from aris.service.types import DbConnection, JsonObject

from aris.core.bus import service


@service
def connect() -> AbstractContextManager[DbConnection]:
    """总线服务：从连接池借一个连接（`with call("store.connect") as conn:`）。"""
    raise NotImplementedError


@service
def db_status() -> JsonObject:
    """总线服务：数据库实例状态（只读，不启动任何东西）。"""
    raise NotImplementedError


@service
def health() -> JsonObject:
    """总线服务：数据库探活。"""
    raise NotImplementedError


@service
def likely_running() -> bool:
    """总线服务：零成本粗判实例是否在跑（只探 socket，不建连接池）。"""
    raise NotImplementedError


@service
def pool_close() -> bool:
    """总线服务：关连接池（备份前「关池 → 停库」用；下次借出会自动重建）。"""
    raise NotImplementedError


@service
def ready() -> bool:
    """总线服务：store.ready —— 2 秒内探活，只回 bool，不抛异常。"""
    raise NotImplementedError


@service
def start(*, autostart: bool = True, init_if_missing: bool = True) -> JsonObject:
    """总线服务：确保数据库可用（缺则自建、没跑则自启）并应用迁移（serve 启动步骤）。"""
    raise NotImplementedError


@service
def pg_diagnose() -> JsonObject:
    """总线服务：PG 来源诊断与安装提示（给 WebUI 状态条）。"""
    raise NotImplementedError


@service
def install_portable() -> JsonObject:
    """总线服务：后台单飞安装便携 PG（只写 <data>/pg，不动 pgdata）。"""
    raise NotImplementedError


@service
def startup_state() -> JsonObject:
    """总线服务：lazy 启动状态（enabled / state / reason），供探活与队列闸门查询。"""
    raise NotImplementedError


@service
def ensure_started() -> bool:
    """总线服务：非阻塞触发 lazy 后台启动（单飞锁）；返回是否新触发。"""
    raise NotImplementedError


@service
def stop(*, only_self_started: bool = True) -> bool:
    """总线服务：停止数据库；默认只停「本次 serve 自启的」，原本在跑的不动。"""
    raise NotImplementedError


__all__ = [
    "connect",
    "db_status",
    "ensure_started",
    "health",
    "install_portable",
    "likely_running",
    "pg_diagnose",
    "pool_close",
    "ready",
    "start",
    "startup_state",
    "stop",
]
