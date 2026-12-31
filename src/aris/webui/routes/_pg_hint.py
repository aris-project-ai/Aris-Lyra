"""把 PG 未就绪的连接异常换算成可操作提示（角色页 / 知识库页共用）。"""

from __future__ import annotations

from aris.service.store import pg_diagnose as bus_store_pg_diagnose

DB_MARKERS = (
    "StoreUnavailable",
    "PoolTimeout",
    "Connection refused",
    "connection failed",
    "could not connect",
    "数据库未运行",
)


def friendly_pg_error(exc: BaseException | str) -> str:
    """连接类异常按诊断契约给可操作提示；其它异常原样返回（不吞真实错误）。"""
    text = str(exc)
    if not any(marker in text for marker in DB_MARKERS):
        return text
    if bus_store_pg_diagnose.bound:
        hint = str((bus_store_pg_diagnose() or {}).get("hint") or "")
        if hint:
            return hint
    return "数据库未就绪：请安装 / 升级系统 PostgreSQL 与 pgvector，或在 WebUI 点击「安装便携版」。"


__all__ = ["friendly_pg_error"]
