"""微信 ClawBot 扫码登录状态机（仅本人绑定）。

以 AstrBot `weixin_oc` 登录逻辑为母本改写（AGPL-3.0-or-later，归属见 __init__.py）。
PIN 当次轮询不带、下一次携带；过期与验证码锁定会重取二维码，超过上限即停止。
日志与异常不输出 bot_token。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from time import monotonic
from typing import Any

from loguru import logger

from .client import (
    DEFAULT_BASE_URL,
    VERIFY_CODE_PATTERN,
    WeixinClawbotClient,
    WeixinClawbotError,
    WeixinClawbotUnavailable,
    code_value,
)

MAX_QR_REFRESH: int = 3
QR_TTL_S: float = 300.0
REDIRECT_HOST_PATTERN = re.compile(
    r"(?:[a-z0-9-]+\.)*(?:weixin\.qq\.com|wechat\.com)", re.ASCII | re.IGNORECASE
)


class QrStatus(StrEnum):
    """腾讯官方二维码状态字。"""

    WAIT = "wait"
    SCANED = "scaned"
    CONFIRMED = "confirmed"
    EXPIRED = "expired"
    NEED_VERIFYCODE = "need_verifycode"
    CONFIRMED_BUT_NEED_VERIFYCODE = "confirmed_but_need_verifycode"
    VERIFY_CODE_BLOCKED = "verify_code_blocked"
    SCANED_BUT_REDIRECT = "scaned_but_redirect"
    BINDED_REDIRECT = "binded_redirect"


@dataclass(frozen=True)
class LoginCredentials:
    """确认登录后签发的凭据；自定义 repr 避免 token 落入日志。"""

    bot_token: str
    ilink_bot_id: str
    baseurl: str
    ilink_user_id: str

    def __repr__(self) -> str:
        return (
            "LoginCredentials(bot_token='***', "
            f"ilink_bot_id={self.ilink_bot_id!r}, baseurl={self.baseurl!r}, "
            f"ilink_user_id={self.ilink_user_id!r})"
        )


@dataclass
class QrCodeRegistration:
    """一次二维码申请的响应与本地有效期。"""

    qrcode: str
    qrcode_img_content: str
    interval: int = 1
    expires_at: float = field(default_factory=lambda: monotonic() + QR_TTL_S)


@dataclass(frozen=True)
class LoginPollResult:
    """一次状态轮询的结果；credentials 仅在 confirmed 时有值。"""

    status: str
    qr_status: str = ""
    credentials: LoginCredentials | None = None
    redirect_host: str = ""
    pin_required: bool = False
    qr_refreshed: bool = False
    message: str = ""


def validate_redirect_host(host: str) -> str:
    """只接受官方微信域（含子域），拒绝端口、路径与伪装后缀。"""
    normalized = host.strip().lower()
    if not REDIRECT_HOST_PATTERN.fullmatch(normalized):
        raise WeixinClawbotError("invalid WeChat redirect host")
    return normalized


def _string_field(data: dict[str, Any], key: str) -> str:
    """提取字符串字段并去空白；其它类型视作空串。"""
    value = data.get(key)
    return value.strip() if isinstance(value, str) else ""


def interpret_qr_status(
    data: dict[str, Any],
    *,
    default_base_url: str = DEFAULT_BASE_URL,
) -> LoginPollResult:
    """把二维码状态响应归一为登录状态机结果；不签发未知状态凭据。"""
    raw_status = _string_field(data, "status")
    if raw_status == QrStatus.BINDED_REDIRECT:
        return LoginPollResult(status=QrStatus.BINDED_REDIRECT.value, qr_status=raw_status)
    if raw_status == QrStatus.VERIFY_CODE_BLOCKED:
        return LoginPollResult(status=QrStatus.VERIFY_CODE_BLOCKED.value, qr_status=raw_status)
    if raw_status == QrStatus.EXPIRED:
        return LoginPollResult(status=QrStatus.EXPIRED.value, qr_status=raw_status)
    ret = code_value(data.get("ret"))
    errcode = code_value(data.get("errcode"))
    if (ret is not None and ret != 0) or (errcode is not None and errcode != 0):
        return LoginPollResult(status="retry", qr_status=raw_status or QrStatus.WAIT.value)
    if raw_status == QrStatus.CONFIRMED:
        bot_token = _string_field(data, "bot_token")
        if not bot_token:
            raise WeixinClawbotError("登录成功但未返回 token")
        base_url = _string_field(data, "baseurl") or default_base_url
        return LoginPollResult(
            status=QrStatus.CONFIRMED.value,
            qr_status=raw_status,
            credentials=LoginCredentials(
                bot_token=bot_token,
                ilink_bot_id=_string_field(data, "ilink_bot_id"),
                baseurl=base_url.rstrip("/"),
                ilink_user_id=_string_field(data, "ilink_user_id"),
            ),
        )
    if raw_status in {
        QrStatus.NEED_VERIFYCODE.value,
        QrStatus.CONFIRMED_BUT_NEED_VERIFYCODE.value,
    }:
        return LoginPollResult(status=raw_status, qr_status=raw_status, pin_required=True)
    if raw_status == QrStatus.SCANED_BUT_REDIRECT:
        host = validate_redirect_host(_string_field(data, "redirect_host"))
        return LoginPollResult(status=raw_status, qr_status=raw_status, redirect_host=host)
    if raw_status in {QrStatus.WAIT.value, QrStatus.SCANED.value}:
        return LoginPollResult(status=raw_status, qr_status=raw_status)
    logger.warning("weixin_clawbot: unexpected QR login status=%r", raw_status)
    return LoginPollResult(
        status="error",
        qr_status=raw_status,
        message="微信二维码登录状态异常",
    )


class WeixinClawbotLogin:
    """扫码登录状态机：申请二维码 → 轮询状态 → 验证码 / 重定向 → 凭据。"""

    def __init__(
        self,
        client: WeixinClawbotClient,
        *,
        local_token_list: list[str] | None = None,
        max_refreshes: int = MAX_QR_REFRESH,
        poll_interval_s: float = 1.0,
    ) -> None:
        self.client = client
        self.local_token_list = list(local_token_list or [])
        self.max_refreshes = max_refreshes
        self.poll_interval_s = poll_interval_s
        self._initial_base_url = client.base_url
        self.registration: QrCodeRegistration | None = None
        self.verify_code: str = ""
        self.redirect_host: str = ""
        self.refresh_count: int = 0
        self.credentials: LoginCredentials | None = None
        self.already_bound: bool = False
        self.stopped: bool = False

    def set_verify_code(self, code: str) -> None:
        """记录手机上读取的数字验证码，供下一次轮询携带。"""
        normalized = code.strip()
        if not VERIFY_CODE_PATTERN.fullmatch(normalized):
            raise ValueError("验证码必须为数字")
        self.verify_code = normalized

    async def request_qrcode(self) -> QrCodeRegistration:
        """申请新二维码，并清空上一次的 PIN 与重定向主机。"""
        data = await self.client.get_bot_qrcode(self.local_token_list)
        qrcode = _string_field(data, "qrcode")
        qrcode_img_content = _string_field(data, "qrcode_img_content")
        if not qrcode or not qrcode_img_content:
            raise WeixinClawbotError("个人微信二维码响应格式异常")
        raw_interval = code_value(data.get("interval"))
        interval = max(raw_interval or 1, 1)
        self.client.base_url = self._initial_base_url
        self.verify_code = ""
        self.redirect_host = ""
        self.registration = QrCodeRegistration(
            qrcode=qrcode, qrcode_img_content=qrcode_img_content, interval=interval
        )
        return self.registration

    async def poll_once(self) -> LoginPollResult:
        """轮询一次二维码状态并驱动状态迁移。"""
        if self.stopped:
            return LoginPollResult(status="stopped", message="登录已停止")
        if self.credentials is not None:
            return LoginPollResult(
                status=QrStatus.CONFIRMED.value,
                qr_status=QrStatus.CONFIRMED.value,
                credentials=self.credentials,
            )
        if self.already_bound:
            return LoginPollResult(
                status=QrStatus.BINDED_REDIRECT.value, qr_status=QrStatus.BINDED_REDIRECT.value
            )
        if self.registration is None:
            await self.request_qrcode()
        assert self.registration is not None
        try:
            data = await self.client.get_qrcode_status(
                self.registration.qrcode, verify_code=self.verify_code
            )
        except WeixinClawbotUnavailable:
            return LoginPollResult(status="retry", qr_status=QrStatus.WAIT.value)

        result = interpret_qr_status(data, default_base_url=self.client.base_url)
        logger.debug("weixin_clawbot: QR login status={}", result.qr_status)

        if result.status in {QrStatus.EXPIRED.value, QrStatus.VERIFY_CODE_BLOCKED.value}:
            self.verify_code = ""
            if self.refresh_count >= self.max_refreshes:
                self.stopped = True
                return LoginPollResult(
                    status="stopped",
                    qr_status=result.qr_status,
                    message="二维码过期或验证码锁定次数超过上限，已停止登录",
                )
            self.refresh_count += 1
            await self.request_qrcode()
            return LoginPollResult(
                status=result.status,
                qr_status=result.qr_status,
                qr_refreshed=True,
                message="已重新申请二维码",
            )
        if result.status == QrStatus.SCANED_BUT_REDIRECT.value and result.redirect_host:
            self.redirect_host = result.redirect_host
            self.client.base_url = f"https://{result.redirect_host}"
        elif result.status in {
            QrStatus.SCANED.value,
            QrStatus.NEED_VERIFYCODE.value,
            QrStatus.CONFIRMED_BUT_NEED_VERIFYCODE.value,
            QrStatus.CONFIRMED.value,
        }:
            # scaned 表示 PIN 已被接受；need_verifycode 表示需要重新输入
            self.verify_code = ""
        if result.status == QrStatus.BINDED_REDIRECT.value:
            self.already_bound = True
        elif result.credentials is not None:
            self.credentials = result.credentials
        return result
