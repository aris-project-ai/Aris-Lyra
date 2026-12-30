"""微信 ClawBot（iLink）协议客户端。

以 AstrBot `weixin_oc` 为母本改写（AGPL-3.0-or-later，归属见本包 __init__.py），
HTTP 层改用 httpx 并支持注入 transport；版本按官方 3.x 族上报。
日志与异常均不输出 bot_token 等凭据。
"""

from __future__ import annotations

import base64
import json
import random
import re
import uuid
from typing import Any

import httpx
from loguru import logger

ILINK_VERSION: tuple[int, int, int] = (3, 1, 0)
# 按官方 buildClientVersion 编码 0x00MMNNPP = (major<<16)|(minor<<8)|patch
ILINK_APP_CLIENT_VERSION: str = str(
    (ILINK_VERSION[0] << 16) | (ILINK_VERSION[1] << 8) | ILINK_VERSION[2]
)
CHANNEL_VERSION: str = ".".join(str(part) for part in ILINK_VERSION)
DEFAULT_BASE_URL: str = "https://ilinkai.weixin.qq.com"
BOT_TYPE: str = "3"
QR_POLL_TIMEOUT_MS: int = 35_000
DEFAULT_API_TIMEOUT_MS: int = 15_000
STALE_TOKEN_PAUSE_S: int = 3_600
SESSION_TIMEOUT_CODE: int = -14
VERIFY_CODE_PATTERN = re.compile(r"[0-9]+", re.ASCII)

ILINK_APP_HEADERS: dict[str, str] = {
    "iLink-App-Id": "bot",
    "iLink-App-ClientVersion": ILINK_APP_CLIENT_VERSION,
}

ENDPOINT_GET_BOT_QRCODE: str = "/ilink/bot/get_bot_qrcode"
ENDPOINT_GET_QRCODE_STATUS: str = "/ilink/bot/get_qrcode_status"
ENDPOINT_GET_UPDATES: str = "/ilink/bot/getupdates"
ENDPOINT_SEND_MESSAGE: str = "/ilink/bot/sendmessage"


def base_info() -> dict[str, str]:
    """构造 Bot POST 请求的 base_info；channel_version 与客户端版本同源。"""
    return {"channel_version": CHANNEL_VERSION, "bot_agent": "Aris"}


def random_wechat_uin() -> str:
    """随机 uint32 的十进制字符串再 base64，作为 X-WECHAT-UIN。"""
    return base64.b64encode(str(random.getrandbits(32)).encode("ascii")).decode("ascii")


def code_value(value: Any) -> int | None:
    """把 ret / errcode 归一为整数；缺失或非法返回 None。"""
    try:
        return int(value)
    except TypeError, ValueError:
        return None


class WeixinClawbotError(RuntimeError):
    """微信 ClawBot 协议错误；消息不包含凭据。"""


class WeixinClawbotUnavailable(WeixinClawbotError):
    """网络超时或服务端临时不可用，调用方应退避重试。"""


class StaleTokenPaused(WeixinClawbotError):
    """getupdates 返回 -14：暂停约 1 小时并保留凭据，不清 token。"""

    def __init__(self, pause_seconds: int = STALE_TOKEN_PAUSE_S) -> None:
        super().__init__(f"getupdates returned -14; pause {pause_seconds}s and keep credentials")
        self.pause_seconds = pause_seconds
        self.keep_credentials: bool = True


class WeixinClawbotClient:
    """iLink Bot HTTP 客户端；可注入 httpx.AsyncBaseTransport 供测试。"""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        bot_token: str = "",
        api_timeout_ms: int = DEFAULT_API_TIMEOUT_MS,
        longpolling_timeout_ms: int = QR_POLL_TIMEOUT_MS,
        transport: httpx.AsyncBaseTransport | None = None,
        get_updates_buf: str = "",
    ) -> None:
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.bot_token = bot_token
        self.api_timeout_ms = api_timeout_ms
        self.longpolling_timeout_ms = longpolling_timeout_ms
        self.get_updates_buf = get_updates_buf
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    def _ensure_client(self) -> httpx.AsyncClient:
        """惰性创建 AsyncClient；长轮询读超时独立放宽。"""
        if self._client is None or self._client.is_closed:
            read_timeout = max(self.api_timeout_ms, self.longpolling_timeout_ms) / 1000
            self._client = httpx.AsyncClient(
                transport=self._transport,
                timeout=httpx.Timeout(self.api_timeout_ms / 1000, read=read_timeout),
                follow_redirects=False,
            )
        return self._client

    async def aclose(self) -> None:
        """关闭底层 HTTP 客户端。"""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def __aenter__(self) -> WeixinClawbotClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    @staticmethod
    def app_headers() -> dict[str, str]:
        """仅应用头：二维码状态轮询只允许携带这两个头。"""
        return dict(ILINK_APP_HEADERS)

    def auth_headers(self) -> dict[str, str]:
        """Bot 请求的鉴权头；无 token 时不带 Authorization。"""
        headers: dict[str, str] = {
            **self.app_headers(),
            "Content-Type": "application/json",
            "AuthorizationType": "ilink_bot_token",
            "X-WECHAT-UIN": random_wechat_uin(),
        }
        if self.bot_token:
            headers["Authorization"] = f"Bearer {self.bot_token}"
        return headers

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, str] | None = None,
        payload: dict[str, Any] | None = None,
        auth: bool = True,
        timeout_ms: int | None = None,
        login_endpoint: bool = False,
    ) -> dict[str, Any]:
        """发送一次 JSON 请求；只把状态码与错误类别写进异常。"""
        url = f"{self.base_url}{endpoint}"
        headers = self.auth_headers() if auth else self.app_headers()
        timeout = (timeout_ms if timeout_ms is not None else self.api_timeout_ms) / 1000
        try:
            response = await self._ensure_client().request(
                method,
                url,
                params=params,
                json=payload,
                headers=headers,
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            logger.warning("weixin_clawbot: {} {} timed out", method, endpoint)
            raise WeixinClawbotUnavailable(f"{method} {endpoint} timed out") from exc
        except httpx.TransportError as exc:
            logger.warning("weixin_clawbot: {} {} transport error", method, endpoint)
            raise WeixinClawbotUnavailable(f"{method} {endpoint} transport error") from exc

        status = response.status_code
        if login_endpoint and status >= 300:
            if status in {408, 429} or status >= 500:
                raise WeixinClawbotUnavailable(f"{method} {endpoint} failed: HTTP {status}")
            raise WeixinClawbotError(f"{method} {endpoint} failed: HTTP {status}")
        if status >= 400:
            raise WeixinClawbotError(f"{method} {endpoint} failed: HTTP {status}")
        text = response.text.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise WeixinClawbotError(f"{method} {endpoint} returned invalid JSON") from exc
        if not isinstance(parsed, dict):
            raise WeixinClawbotError(f"{method} {endpoint} returned non-object JSON")
        return parsed

    async def get_bot_qrcode(
        self,
        local_token_list: list[str] | None = None,
    ) -> dict[str, Any]:
        """申请登录二维码；请求体只带 local_token_list。"""
        return await self._request(
            "POST",
            ENDPOINT_GET_BOT_QRCODE,
            params={"bot_type": BOT_TYPE},
            payload={"local_token_list": list(local_token_list or [])},
            auth=True,
            login_endpoint=True,
        )

    async def get_qrcode_status(
        self,
        qrcode: str,
        verify_code: str = "",
    ) -> dict[str, Any]:
        """35 秒长轮询二维码状态；只带应用头，不带鉴权三头。"""
        if not qrcode:
            raise ValueError("missing qrcode")
        params = {"qrcode": qrcode}
        if verify_code:
            if not VERIFY_CODE_PATTERN.fullmatch(verify_code):
                raise ValueError("invalid verify code")
            params["verify_code"] = verify_code
        return await self._request(
            "GET",
            ENDPOINT_GET_QRCODE_STATUS,
            params=params,
            auth=False,
            timeout_ms=self.longpolling_timeout_ms,
            login_endpoint=True,
        )

    async def get_updates(self, get_updates_buf: str | None = None) -> dict[str, Any]:
        """长轮询收消息；-14 抛 StaleTokenPaused，仅非空游标才推进。"""
        cursor = self.get_updates_buf if get_updates_buf is None else get_updates_buf
        data = await self._request(
            "POST",
            ENDPOINT_GET_UPDATES,
            payload={"get_updates_buf": cursor, "base_info": base_info()},
            auth=True,
            timeout_ms=self.longpolling_timeout_ms,
        )
        ret = code_value(data.get("ret"))
        errcode = code_value(data.get("errcode"))
        if ret == SESSION_TIMEOUT_CODE or errcode == SESSION_TIMEOUT_CODE:
            logger.warning("weixin_clawbot: getupdates returned -14; pause and keep credentials")
            raise StaleTokenPaused()
        if (ret is not None and ret != 0) or (errcode is not None and errcode != 0):
            raise WeixinClawbotError(f"getupdates failed: ret={ret}, errcode={errcode}")
        next_buf = data.get("get_updates_buf")
        if isinstance(next_buf, str) and next_buf:
            self.get_updates_buf = next_buf
        return data

    async def send_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        """发送消息；按 ret 判成功（缺 ret 不报错），不要求返回 message_id。"""
        data = await self._request(
            "POST",
            ENDPOINT_SEND_MESSAGE,
            payload={"msg": msg, "base_info": base_info()},
            auth=True,
        )
        ret = code_value(data.get("ret"))
        if ret is not None and ret != 0:
            raise WeixinClawbotError(f"sendmessage failed: ret={ret}")
        return data

    async def send_text(
        self,
        *,
        to_user_id: str,
        context_token: str,
        text: str,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """发送文本消息；每次生成唯一 client_id 支持幂等语义。"""
        if not to_user_id or not context_token:
            raise ValueError("to_user_id and context_token are required")
        msg: dict[str, Any] = {
            "from_user_id": "",
            "to_user_id": to_user_id,
            "client_id": client_id or uuid.uuid4().hex,
            "message_type": 2,
            "message_state": 2,
            "context_token": context_token,
            "item_list": [{"type": 1, "text_item": {"text": text}}],
        }
        return await self.send_message(msg)
