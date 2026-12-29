"""消息平台 CLI：账号状态与微信 ClawBot 扫码登录。"""

from __future__ import annotations

import argparse
import asyncio

from aris.i18n import t
from aris.service.platforms import status as bus_platforms_status


def _cmd_platforms(args: argparse.Namespace) -> int:
    command = getattr(args, "platforms_command", "status")
    if command == "status":
        return _status()
    if command == "login":
        return _login(str(args.account_id))
    print(t("cli.platforms.unknown_command", command=command))
    return 1


def _status() -> int:
    if not bus_platforms_status.bound:
        print(t("cli.platforms.not_assembled"))
        return 1
    accounts = bus_platforms_status() or []
    if not accounts:
        print(t("cli.platforms.empty"))
        return 0
    for acc in accounts:
        name = acc.get("name") or acc.get("id")
        platform = acc.get("platform") or acc.get("type", "-")
        status = acc.get("status", "-")
        cid = acc.get("cid") or "-"
        print(f"{acc.get('id', '')}  {name}  [{platform}]  {status}  cid={cid}")
        if acc.get("last_error"):
            print(f"    {acc['last_error']}")
    return 0


def _login(account_id: str) -> int:
    """微信 ClawBot 扫码登录：展示二维码 → 长轮询 → 提交数字验证码 → 持久化凭据。"""
    from ...platforms.login_service import login_interactive

    try:
        ok, message = asyncio.run(login_interactive(account_id))
    except Exception as exc:  # noqa: BLE001 —— CLI 给出可读失败原因
        print(t("cli.platforms.login_failed", error=exc))
        return 1
    print(message)
    return 0 if ok else 1


__all__ = ["_cmd_platforms"]
