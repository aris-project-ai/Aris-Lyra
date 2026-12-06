"""登录策略（§4.4 2026-11-13 定）：密码 / token 双方式，device_id 沿用不轮换。

- 密码登录：`login()`，**首次不传 device_id**（homeserver 生成后持久化）；
  重登**显式带同一 device_id**（client.device_id 属性赋值后 login）。
- token 恢复：`restore_login(user_id, device_id, access_token)` 接管；
  token 值从 secrets.toml（`access_token_env` 指向的环境变量）。
- 401 + M_UNKNOWN_TOKEN：有密码 → 密码重登（沿用 device_id）；失败标「需重登」。
"""

from __future__ import annotations

import os
from typing import Any

from loguru import logger
from nio import AsyncClient, LoginError, WhoamiResponse


def _secret(env_name: str) -> str:
    """从环境变量读密钥（secrets.toml 在启动时注入 os.environ）。"""
    from aris.infra.settings import ensure_config_loaded

    ensure_config_loaded()
    return os.environ.get(env_name, "")


def _password_env(account: Any) -> str:
    """密码环境变量名：MATRIX_<账号大写>_PASSWORD。"""
    safe = account.id.upper().replace("-", "_").replace(".", "_")
    return f"MATRIX_{safe}_PASSWORD"


async def ensure_login(client: AsyncClient, account: Any) -> str:
    """确保 client 已持有效会话；返回 device_id。"""
    state_device = account.device_id
    token = _secret(account.access_token_env)
    if token and state_device:
        client.restore_login(
            user_id=account.user_id,
            device_id=state_device,
            access_token=token,
        )
        client.access_token = token
        who = await client.whoami()
        if isinstance(who, WhoamiResponse):
            logger.info(f"[{account.id}] token 恢复成功（device {who.device_id}）")
            return who.device_id or state_device
        logger.warning(f"[{account.id}] token 失效（{getattr(who, 'status_code', '?')}）")

    password = _secret(_password_env(account))
    if not password:
        raise RuntimeError(
            f"账号 {account.id} 需重新登录：无有效 token，且未配置 {_password_env(account)}"
        )
    if state_device:
        client.device_id = state_device  # 重登沿用（soft logout 要求；E2EE 断代防护）
    resp = await client.login(password, device_name=f"aris-{account.id}")
    if isinstance(resp, LoginError):
        raise RuntimeError(f"账号 {account.id} 密码登录失败：{resp.status_code}/{resp.errcode}")
    logger.info(f"[{account.id}] 密码登录成功（device {resp.device_id}）")
    return resp.device_id


__all__ = ["_password_env", "_secret", "ensure_login"]
