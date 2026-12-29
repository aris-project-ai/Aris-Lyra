"""微信 ClawBot 扫码登录后端服务（CLI 与 WebUI 共用）。

凭据只写 secrets.toml 的 [platform.<账号 id>] bot_token，其余登录与同步态写
<data>/state/platforms/<account>/weixin_clawbot.json；任何日志与错误信息不含 token。
"""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass, field
from typing import Any

import tomlkit
from loguru import logger

from aris.infra import paths

from .adapters.weixin_clawbot import LoginCredentials, WeixinClawbotClient, WeixinClawbotLogin
from .config import PlatformAccount, PlatformsConfigError, load_platforms
from .state import load_state, save_state

SESSION_TTL_S = 300.0
MAX_SESSIONS = 256
STATE_TYPE = "weixin_clawbot"


@dataclass
class LoginSession:
    """一次扫码登录会话（内存态，最多 5 分钟）。"""

    account_id: str
    login: WeixinClawbotLogin
    started_at: float = field(default_factory=time.monotonic)
    qrcode: str = ""
    qrcode_img_content: str = ""
    status: str = "pending"
    message: str = ""

    def view(self) -> dict[str, Any]:
        """给 CLI / WebUI 的安全视图（绝不含 bot_token）。"""
        return {
            "account_id": self.account_id,
            "status": self.status,
            "message": self.message,
            "qrcode_img_content": self.qrcode_img_content,
            "redirect_host": self.login.redirect_host,
            "refresh_count": self.login.refresh_count,
        }


_sessions: dict[str, LoginSession] = {}


def _weixin_accounts() -> dict[str, PlatformAccount]:
    try:
        config = load_platforms()
    except PlatformsConfigError as exc:
        raise ValueError(f"platforms.toml 非法：{exc}") from exc
    return {acc.id: acc for acc in config.accounts if acc.type == STATE_TYPE}


def _state_credentials(account_id: str) -> dict[str, Any]:
    data = load_state(account_id, platform_type=STATE_TYPE)
    payload: dict[str, Any] = {}
    for key in ("ilink_bot_id", "baseurl", "ilink_user_id", "get_updates_buf", "context_tokens"):
        if key in data:
            payload[key] = data[key]
    return payload


def _persist_credentials(account_id: str, creds: LoginCredentials) -> None:
    """bot_token 进 secrets.toml；其余凭据与状态进账号状态文件。"""
    secret_path = paths.config_dir() / "secrets.toml"
    doc = (
        tomlkit.parse(secret_path.read_text(encoding="utf-8"))
        if secret_path.is_file()
        else tomlkit.document()
    )
    platform = doc.get("platform")
    if platform is None or not isinstance(platform, dict):
        platform = tomlkit.table()
        doc["platform"] = platform
    entry = platform.get(account_id)
    if entry is None or not isinstance(entry, dict):
        entry = tomlkit.table()
        platform[account_id] = entry
    entry["bot_token"] = creds.bot_token
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    secret_path.write_text(tomlkit.dumps(doc), encoding="utf-8")
    with contextlib.suppress(OSError):
        secret_path.chmod(0o600)
    save_state(
        account_id,
        {
            "ilink_bot_id": creds.ilink_bot_id,
            "baseurl": creds.baseurl,
            "ilink_user_id": creds.ilink_user_id,
            "status": "connecting",
        },
        platform_type=STATE_TYPE,
    )
    logger.info(f"[{account_id}] 微信 ClawBot 登录凭据已持久化")


def _new_session(account_id: str) -> LoginSession:
    state = _state_credentials(account_id)
    base_url = str(state.get("baseurl") or "")
    client = WeixinClawbotClient(
        base_url=base_url,
        transport=None,
        get_updates_buf=str(state.get("get_updates_buf") or ""),
    )
    local_tokens: list[str] = []
    import aris.infra.settings as settings_module

    existing_token = settings_module.secret("platform", account_id, "bot_token") or ""
    if existing_token:
        local_tokens = [existing_token]
        client.bot_token = existing_token
    login = WeixinClawbotLogin(client, local_token_list=local_tokens)
    return LoginSession(account_id=account_id, login=login)


async def start_login(account_id: str) -> dict[str, Any]:
    """申请二维码并缓存登录会话（CLI / WebUI 共用）。"""
    accounts = _weixin_accounts()
    if account_id not in accounts:
        raise ValueError(f"账号 {account_id} 不存在或不是 weixin_clawbot 类型")
    now = time.monotonic()
    for key, session in list(_sessions.items()):
        if now - session.started_at > SESSION_TTL_S:
            _sessions.pop(key, None)
    if len(_sessions) >= MAX_SESSIONS:
        oldest = min(_sessions, key=lambda k: _sessions[k].started_at)
        _sessions.pop(oldest, None)
    session = _new_session(account_id)
    result = await session.login.request_qrcode()
    session.qrcode = result.qrcode
    session.qrcode_img_content = result.qrcode_img_content
    session.status = "pending"
    session.message = "等待扫码"
    _sessions[account_id] = session
    return session.view()


async def poll_login(account_id: str) -> dict[str, Any]:
    """轮询一次扫码状态；confirmed 时持久化凭据并结束会话。"""
    session = _sessions.get(account_id)
    if session is None:
        return {"account_id": account_id, "status": "expired", "message": "登录会话不存在或已过期"}
    result = await session.login.poll_once()
    session.status = result.status
    session.message = result.message
    if result.qr_refreshed and session.login.registration is not None:
        session.qrcode = session.login.registration.qrcode
        session.qrcode_img_content = session.login.registration.qrcode_img_content
    if result.credentials is not None:
        _persist_credentials(account_id, result.credentials)
        session.status = "created"
        session.message = "登录成功，凭据已保存"
        _sessions.pop(account_id, None)
    elif result.status in {"stopped", "already_bound", "denied", "error"}:
        _sessions.pop(account_id, None)
    return session.view()


def submit_code(account_id: str, code: str) -> dict[str, Any]:
    """提交手机显示的数字验证码（下一次轮询携带）。"""
    session = _sessions.get(account_id)
    if session is None:
        return {"account_id": account_id, "status": "expired", "message": "登录会话不存在或已过期"}
    session.login.set_verify_code(code)
    session.status = "verifying"
    session.message = "验证码已提交，等待确认"
    return session.view()


def login_status(account_id: str) -> dict[str, Any]:
    session = _sessions.get(account_id)
    return session.view() if session else {"account_id": account_id, "status": "idle"}


async def login_interactive(account_id: str) -> tuple[bool, str]:
    """CLI 交互流程：终端二维码 → 轮询 → 输入数字验证码 → 持久化。"""
    import qrcode

    from aris.i18n import t

    view = await start_login(account_id)
    url = view["qrcode_img_content"]
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    qr.print_ascii(invert=True)
    print(t("cli.platforms.login_qr", url=url))
    deadline = time.monotonic() + SESSION_TTL_S
    while time.monotonic() < deadline:
        view = await poll_login(account_id)
        state = view["status"]
        if state == "created":
            return True, t("cli.platforms.login_ok", account=account_id)
        if state in {"stopped", "error", "denied"}:
            return False, view.get("message") or t("cli.platforms.login_failed", error=state)
        if state == "already_bound":
            return False, t("cli.platforms.login_already_bound")
        if state == "need_verifycode":
            code = input(t("cli.platforms.login_pin")).strip()
            if code:
                submit_code(account_id, code)
        if view.get("qr_refreshed"):
            print(t("cli.platforms.login_retry", count=view.get("refresh_count", 1)))
            url = view["qrcode_img_content"]
            qr = qrcode.QRCode(border=1)
            qr.add_data(url)
            qr.make(fit=True)
            qr.print_ascii(invert=True)
        time.sleep(1.0)
    return False, t("cli.platforms.login_stopped")


__all__ = [
    "login_interactive",
    "login_status",
    "poll_login",
    "start_login",
    "submit_code",
]
