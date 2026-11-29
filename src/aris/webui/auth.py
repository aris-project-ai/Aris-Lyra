"""鉴权中间件——密码登录 + HMAC 签名 cookie session。

密码来源：data/config/secrets.toml 的 ARIS_WEBUI_PASSWORD。会话：aris_session cookie，payload 含签发
时间 + 过期时间，HMAC-SHA256 签名。

**无密码模式（2026-09-18 定案）**：未配置 `ARIS_WEBUI_PASSWORD` 时进入免鉴权模式
（本机开发省事），但**只允许绑回环地址**——`resolve_bind_host()` 会把非回环地址
降级为 127.0.0.1，避免管理后台裸奔到局域网。配置了密码则行为与以前完全一致。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import RedirectResponse

# HMAC 签名密钥：从环境变量取，不存在时用随机值（每次重启失效——合理，运维场景）
_SECRET: str | None = None  # 惰性读取，避免 import 时依赖环境变量


def _get_secret() -> str:
    global _SECRET
    if _SECRET is None:
        _SECRET = os.environ.get("ARIS_WEBUI_HMAC_SECRET", secrets.token_hex(32))
    return _SECRET


_COOKIE_NAME = "aris_session"
_DEFAULT_MAX_AGE = 7 * 24 * 3600  # 7 天

# 回环地址（无密码模式只允许绑这些）
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}

# 不需要鉴权的路径：/login 精确匹配，/static/ 前缀匹配
# （前缀过宽会让 /loginfoo 之类伪造路径绕过中间件，故分开处理）
_PUBLIC_EXACT = {"/login"}
_PUBLIC_PREFIXES = ("/static/",)


def _is_public(path: str) -> bool:
    """判断请求路径是否免鉴权。"""
    return path in _PUBLIC_EXACT or path.startswith(_PUBLIC_PREFIXES)


def _sign(payload: str) -> str:
    """HMAC-SHA256 签名。"""
    return hmac.new(_get_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()


def create_session_cookie(max_age: int = _DEFAULT_MAX_AGE) -> tuple[str, int]:
    """创建签名 session cookie 值：payload.signature，返回 (value, max_age)。"""
    now = int(time.time())
    payload = f"{now}.{now + max_age}"
    sig = _sign(payload)
    return f"{payload}.{sig}", max_age


def verify_session(cookie_value: str) -> bool:
    """验证 session cookie 签名与过期时间。"""
    parts = cookie_value.split(".")
    if len(parts) != 3:
        return False
    payload, sig = f"{parts[0]}.{parts[1]}", parts[2]
    if not hmac.compare_digest(sig, _sign(payload)):
        return False
    try:
        _issued, expires = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    return time.time() < expires


def _password_hash() -> str:
    """读 `ARIS_WEBUI_PASSWORD_HASH`（scrypt 哈希，推荐）。"""
    return os.environ.get("ARIS_WEBUI_PASSWORD_HASH", "").strip()


def _legacy_password() -> str:
    """读旧明文 `ARIS_WEBUI_PASSWORD`（仅兼容老配置）。

    **已弃用，未来版本移除**：明文密码不该落盘，请用 `aris web password set`
    或 WebUI 设置页改成 hash（写 `ARIS_WEBUI_PASSWORD_HASH`）。
    """
    return os.environ.get("ARIS_WEBUI_PASSWORD", "")


def warn_legacy_password() -> None:
    """旧明文密码存在时提醒迁移（只提示，不阻断登录）。"""
    if _legacy_password() and not _password_hash():
        from loguru import logger

        logger.warning(
            "检测到明文密码 ARIS_WEBUI_PASSWORD：请改用 `aris web password set` 存入哈希"
            "（该兼容项将在未来版本移除）"
        )


def is_password_configured() -> bool:
    """是否已配置登录密码（hash 优先，兼容旧明文）。"""
    return bool(_password_hash() or _legacy_password())


def check_password(password: str) -> bool:
    """验证密码：优先 scrypt hash，退回旧明文（常量时间比较）。"""
    encoded = _password_hash()
    if encoded:
        from .password import verify_password

        return verify_password(password, encoded)
    expected = _legacy_password()
    if not expected:
        return False
    return secrets.compare_digest(password, expected)


def resolve_bind_host(host: str) -> tuple[str, str]:
    """无密码模式的监听地址护栏。

    返回 ``(实际绑定地址, 提示文本)``：未配置密码时，非回环地址一律降级为
    ``127.0.0.1``（提示非空）；配置了密码则原样返回（提示为空）。
    """
    if is_password_configured() or host.strip() in _LOOPBACK_HOSTS:
        return host, ""
    return "127.0.0.1", (
        f"未配置 ARIS_WEBUI_PASSWORD：已把监听地址从 {host} 降级为 127.0.0.1（免鉴权模式"
        "仅限本机）。需要局域网访问请在 data/config/secrets.toml 里设置 ARIS_WEBUI_PASSWORD。"
    )


class AuthMiddleware(BaseHTTPMiddleware):
    """HTTP 中间件：未登录请求重定向到 /login；无密码模式直接放行。"""

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        """中间件入口：公开路径放行，其余校验 session cookie，未登录重定向到 /login。"""
        path = request.url.path
        if _is_public(path):
            return await call_next(request)

        # 无密码模式：显式整段放行（不是"任意匹配即通过"，避免松匹配式绕过）
        if not is_password_configured():
            return await call_next(request)

        # 检查 session cookie
        cookie = request.cookies.get(_COOKIE_NAME)
        if cookie and verify_session(cookie):
            return await call_next(request)

        # 未登录 → 重定向到登录页
        return RedirectResponse(url="/login", status_code=302)
