"""微信 ClawBot 协议客户端与扫码登录状态机的本地 fake HTTP 测试。"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

import aris.platforms.adapters.weixin_clawbot.client as client_mod
from aris.platforms.adapters.weixin_clawbot import (
    CHANNEL_VERSION,
    DEFAULT_BASE_URL,
    ILINK_APP_CLIENT_VERSION,
    ILINK_APP_HEADERS,
    STALE_TOKEN_PAUSE_S,
    StaleTokenPaused,
    WeixinClawbotClient,
    WeixinClawbotError,
    WeixinClawbotLogin,
    WeixinClawbotUnavailable,
    base_info,
    interpret_qr_status,
    validate_redirect_host,
)

TEST_TOKEN = "test-bot-token-value"


def _make_client(
    handler: Callable[[httpx.Request], httpx.Response],
    **kwargs: Any,
) -> WeixinClawbotClient:
    """构造带 MockTransport 的客户端。"""
    kwargs.setdefault("bot_token", TEST_TOKEN)
    return WeixinClawbotClient(transport=httpx.MockTransport(handler), **kwargs)


def _queued(
    responses: list[Any],
    requests: list[httpx.Request],
) -> Callable[[httpx.Request], httpx.Response]:
    """按顺序返回预设响应并记录请求。"""

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        item = responses.pop(0)
        return item if isinstance(item, httpx.Response) else httpx.Response(200, json=item)

    return handler


def _query(request: httpx.Request) -> dict[str, list[str]]:
    """取请求查询参数。"""
    return parse_qs(urlparse(str(request.url)).query)


def test_version_constants() -> None:
    """版本按官方 3.x 三段格式编码，与 channel_version 同源。"""
    assert ILINK_APP_CLIENT_VERSION == "196864"
    assert CHANNEL_VERSION == "3.1.0"
    assert base_info() == {"channel_version": "3.1.0", "bot_agent": "Aris"}


def test_empty_base_url_falls_back_to_default() -> None:
    """首次登录状态里没有 baseurl，客户端须回落到官方默认地址。"""
    assert WeixinClawbotClient(base_url="").base_url == DEFAULT_BASE_URL


def test_x_wechat_uin_base64(monkeypatch: pytest.MonkeyPatch) -> None:
    """X-WECHAT-UIN 为随机 uint32 十进制串的 base64。"""
    requests: list[httpx.Request] = []

    async def scenario() -> None:
        async with _make_client(
            _queued([{"qrcode": "q", "qrcode_img_content": "img"}], requests),
            bot_token="",
        ) as client:
            await client.get_bot_qrcode()

    asyncio.run(scenario())
    uin = requests[0].headers["X-WECHAT-UIN"]
    decoded = base64.b64decode(uin).decode("ascii")
    assert decoded.isdigit()
    assert 0 <= int(decoded) < 2**32

    monkeypatch.setattr(client_mod.random, "getrandbits", lambda _bits: 4294967295)
    fixed_requests: list[httpx.Request] = []

    async def fixed_scenario() -> None:
        async with _make_client(
            _queued([{"qrcode": "q", "qrcode_img_content": "img"}], fixed_requests),
            bot_token="",
        ) as client:
            await client.get_bot_qrcode()

    asyncio.run(fixed_scenario())
    assert fixed_requests[0].headers["X-WECHAT-UIN"] == base64.b64encode(b"4294967295").decode(
        "ascii"
    )


def test_headers_and_base_info() -> None:
    """验证应用头、鉴权头、二维码轮询例外及 base_info。"""
    requests: list[httpx.Request] = []
    responses: list[Any] = [
        {"qrcode": "qr-1", "qrcode_img_content": "img-1"},
        {"status": "wait"},
        {"ret": 0, "get_updates_buf": "buf-1"},
        {"ret": 0},
    ]

    async def scenario() -> None:
        async with _make_client(_queued(responses, requests)) as client:
            await client.get_bot_qrcode(["old-token"])
            await client.get_qrcode_status("qr-1")
            await client.get_updates()
            await client.send_text(to_user_id="user-1", context_token="ctx-1", text="你好")

    asyncio.run(scenario())
    assert len(requests) == 4

    qr_req = requests[0]
    assert qr_req.method == "POST"
    assert str(qr_req.url) == f"{DEFAULT_BASE_URL}/ilink/bot/get_bot_qrcode?bot_type=3"
    assert qr_req.content and b"old-token" in qr_req.content
    assert qr_req.headers["iLink-App-Id"] == ILINK_APP_HEADERS["iLink-App-Id"]
    assert qr_req.headers["iLink-App-ClientVersion"] == ILINK_APP_HEADERS["iLink-App-ClientVersion"]
    assert qr_req.headers["AuthorizationType"] == "ilink_bot_token"
    assert qr_req.headers["Authorization"] == f"Bearer {TEST_TOKEN}"
    assert "X-WECHAT-UIN" in qr_req.headers

    status_req = requests[1]
    assert status_req.method == "GET"
    assert _query(status_req) == {"qrcode": ["qr-1"]}
    assert status_req.headers["iLink-App-Id"] == ILINK_APP_HEADERS["iLink-App-Id"]
    assert (
        status_req.headers["iLink-App-ClientVersion"]
        == ILINK_APP_HEADERS["iLink-App-ClientVersion"]
    )
    for forbidden in ("Authorization", "AuthorizationType", "X-WECHAT-UIN", "Content-Type"):
        assert forbidden not in status_req.headers

    updates_req = requests[2]
    assert str(updates_req.url) == f"{DEFAULT_BASE_URL}/ilink/bot/getupdates"
    assert updates_req.headers["Authorization"] == f"Bearer {TEST_TOKEN}"
    assert updates_req.headers["AuthorizationType"] == "ilink_bot_token"
    updates_body = json.loads(updates_req.content)
    assert updates_body == {"get_updates_buf": "", "base_info": base_info()}

    send_req = requests[3]
    assert str(send_req.url) == f"{DEFAULT_BASE_URL}/ilink/bot/sendmessage"
    send_body = json.loads(send_req.content)
    assert send_body["base_info"] == base_info()
    msg = send_body["msg"]
    assert msg["to_user_id"] == "user-1"
    assert msg["context_token"] == "ctx-1"
    assert msg["message_type"] == 2 and msg["message_state"] == 2
    assert msg["client_id"]
    assert msg["item_list"] == [{"type": 1, "text_item": {"text": "你好"}}]


def test_qr_login_pin_flow() -> None:
    """wait → scaned → need_verifycode → PIN → scaned → confirmed。"""
    requests: list[httpx.Request] = []
    responses: list[Any] = [
        {"qrcode": "qr-1", "qrcode_img_content": "img-1"},
        {"status": "wait"},
        {"status": "scaned"},
        {"status": "need_verifycode"},
        {"status": "scaned"},
        {
            "status": "confirmed",
            "bot_token": "new-bot-token",
            "ilink_bot_id": "bot-9",
            "baseurl": "https://ilinkai.weixin.qq.com/",
            "ilink_user_id": "user-9",
        },
    ]

    async def scenario() -> None:
        async with _make_client(_queued(responses, requests)) as client:
            login = WeixinClawbotLogin(client)
            reg = await login.request_qrcode()
            assert reg.qrcode == "qr-1" and reg.qrcode_img_content == "img-1"
            assert (await login.poll_once()).status == "wait"
            assert (await login.poll_once()).status == "scaned"
            need_pin = await login.poll_once()
            assert need_pin.status == "need_verifycode" and need_pin.pin_required
            assert login.verify_code == ""
            login.set_verify_code("654321")
            assert (await login.poll_once()).status == "scaned"
            assert login.verify_code == ""
            confirmed = await login.poll_once()
            assert confirmed.status == "confirmed"
            assert confirmed.credentials is not None
            assert confirmed.credentials.bot_token == "new-bot-token"
            assert confirmed.credentials.ilink_bot_id == "bot-9"
            assert confirmed.credentials.baseurl == "https://ilinkai.weixin.qq.com"
            assert confirmed.credentials.ilink_user_id == "user-9"
            assert "new-bot-token" not in repr(confirmed.credentials)

    asyncio.run(scenario())
    status_queries = [_query(req) for req in requests[1:]]
    assert "verify_code" not in status_queries[0]
    assert "verify_code" not in status_queries[1]
    assert "verify_code" not in status_queries[2]
    assert status_queries[3] == {"qrcode": ["qr-1"], "verify_code": ["654321"]}
    assert "verify_code" not in status_queries[4]


def test_confirmed_but_need_verifycode() -> None:
    """confirmed_but_need_verifycode 也需下一次轮询携带 PIN。"""
    requests: list[httpx.Request] = []
    responses: list[Any] = [
        {"qrcode": "qr-2", "qrcode_img_content": "img-2"},
        {"status": "confirmed_but_need_verifycode"},
        {"status": "scaned"},
        {"status": "confirmed", "bot_token": "bt-2", "ilink_bot_id": "bot-2"},
    ]

    async def scenario() -> None:
        async with _make_client(_queued(responses, requests)) as client:
            login = WeixinClawbotLogin(client)
            await login.request_qrcode()
            assert (await login.poll_once()).pin_required
            login.set_verify_code("112233")
            assert (await login.poll_once()).status == "scaned"
            assert login.verify_code == ""
            result = await login.poll_once()
            assert result.credentials is not None
            assert result.credentials.baseurl == DEFAULT_BASE_URL
            assert result.credentials.ilink_user_id == ""

    asyncio.run(scenario())
    assert _query(requests[2]) == {"qrcode": ["qr-2"], "verify_code": ["112233"]}


@pytest.mark.parametrize("status", ["expired", "verify_code_blocked"])
def test_qr_refresh_limit(status: str) -> None:
    """过期与验证码锁定重取二维码，超过 3 次重取即停止。"""
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST":
            index = sum(1 for item in requests if item.method == "POST")
            return httpx.Response(200, json={"qrcode": f"qr-{index}", "qrcode_img_content": "img"})
        return httpx.Response(200, json={"status": status})

    async def scenario() -> None:
        async with _make_client(handler) as client:
            login = WeixinClawbotLogin(client, max_refreshes=3)
            await login.request_qrcode()
            for _ in range(3):
                result = await login.poll_once()
                assert result.status == status and result.qr_refreshed
            stopped = await login.poll_once()
            assert stopped.status == "stopped"
            assert login.stopped and login.refresh_count == 3
            assert login.credentials is None

    asyncio.run(scenario())
    assert sum(1 for item in requests if item.method == "POST") == 4
    assert sum(1 for item in requests if item.method == "GET") == 4


def test_qr_redirect_whitelist() -> None:
    """scaned_but_redirect 切换官方域名，后续轮询走新 host。"""
    requests: list[httpx.Request] = []
    responses: list[Any] = [
        {"qrcode": "qr-3", "qrcode_img_content": "img-3"},
        {"status": "scaned_but_redirect", "redirect_host": "ilinkai.weixin.qq.com"},
        {"status": "wait"},
    ]

    async def scenario() -> None:
        async with _make_client(_queued(responses, requests)) as client:
            login = WeixinClawbotLogin(client)
            await login.request_qrcode()
            redirected = await login.poll_once()
            assert redirected.status == "scaned_but_redirect"
            assert redirected.redirect_host == "ilinkai.weixin.qq.com"
            assert login.redirect_host == "ilinkai.weixin.qq.com"
            assert client.base_url == "https://ilinkai.weixin.qq.com"
            assert (await login.poll_once()).status == "wait"

    asyncio.run(scenario())
    assert urlparse(str(requests[2].url)).hostname == "ilinkai.weixin.qq.com"
    assert validate_redirect_host("Sub.WeChat.com") == "sub.wechat.com"


@pytest.mark.parametrize(
    "host",
    [
        "evil.com",
        "ilinkai.weixin.qq.com.evil.com",
        "https://ilinkai.weixin.qq.com",
        "ilinkai.weixin.qq.com:443",
        "weixin.qq.com@evil.com",
    ],
)
def test_redirect_rejects_non_official_host(host: str) -> None:
    """非白名单重定向主机必须拒绝，不能切换 base_url。"""
    with pytest.raises(WeixinClawbotError):
        validate_redirect_host(host)
    with pytest.raises(WeixinClawbotError):
        interpret_qr_status({"status": "scaned_but_redirect", "redirect_host": host})


def test_binded_redirect_no_credentials() -> None:
    """binded_redirect 表示已绑定，不签发新凭证。"""
    requests: list[httpx.Request] = []
    responses: list[Any] = [
        {"qrcode": "qr-4", "qrcode_img_content": "img-4"},
        {"status": "binded_redirect"},
    ]

    async def scenario() -> None:
        async with _make_client(_queued(responses, requests)) as client:
            login = WeixinClawbotLogin(client)
            await login.request_qrcode()
            result = await login.poll_once()
            assert result.status == "binded_redirect"
            assert result.credentials is None
            assert login.already_bound and login.credentials is None
            assert (await login.poll_once()).status == "binded_redirect"

    asyncio.run(scenario())
    assert len(requests) == 2


def test_cursor_advances_only_when_nonempty() -> None:
    """仅服务端返回非空 get_updates_buf 时推进游标。"""
    requests: list[httpx.Request] = []
    responses: list[Any] = [
        {"ret": 0, "get_updates_buf": "buf-1"},
        {"ret": 0, "get_updates_buf": ""},
        {"ret": 0},
    ]

    async def scenario() -> None:
        async with _make_client(_queued(responses, requests)) as client:
            for _ in range(3):
                await client.get_updates()
            assert client.get_updates_buf == "buf-1"

    asyncio.run(scenario())
    cursors = [json.loads(req.content)["get_updates_buf"] for req in requests]
    assert cursors == ["", "buf-1", "buf-1"]


@pytest.mark.parametrize(
    "payload",
    [{"ret": -14}, {"errcode": -14}, {"ret": 0, "errcode": -14}],
)
def test_stale_token_paused_keeps_credentials(payload: dict[str, int]) -> None:
    """ret 或 errcode 为 -14 时暂停约 1 小时且保留凭据。"""
    requests: list[httpx.Request] = []

    async def scenario() -> None:
        async with _make_client(
            _queued([payload], requests),
            get_updates_buf="initial-buf",
        ) as client:
            with pytest.raises(StaleTokenPaused) as exc_info:
                await client.get_updates()
            assert exc_info.value.pause_seconds == STALE_TOKEN_PAUSE_S == 3600
            assert exc_info.value.keep_credentials
            assert client.bot_token == TEST_TOKEN
            assert client.get_updates_buf == "initial-buf"

    asyncio.run(scenario())


def test_sendmessage_ret_success_without_message_id() -> None:
    """按 ret 判成功：缺 ret 不报错，ret!=0 报错，不要求 message_id。"""
    requests: list[httpx.Request] = []
    responses: list[Any] = [{"ret": 0, "errmsg": "ok"}, {}, {"ret": 10001}]

    async def scenario() -> None:
        async with _make_client(_queued(responses, requests)) as client:
            assert (await client.send_text(to_user_id="u1", context_token="ctx-1", text="第一条"))[
                "ret"
            ] == 0
            assert (
                await client.send_text(to_user_id="u1", context_token="ctx-1", text="第二条") == {}
            )
            with pytest.raises(WeixinClawbotError) as exc_info:
                await client.send_text(to_user_id="u1", context_token="ctx-1", text="第三条")
            assert "10001" in str(exc_info.value)
            assert TEST_TOKEN not in str(exc_info.value)

    asyncio.run(scenario())
    bodies = [json.loads(req.content) for req in requests]
    client_ids = [body["msg"]["client_id"] for body in bodies]
    assert len(set(client_ids)) == 3
    assert all(body["base_info"] == base_info() for body in bodies)


def test_transport_errors_never_leak_token() -> None:
    """网络超时与 HTTP 错误转为统一异常，消息不含 bot_token。"""
    requests: list[httpx.Request] = []

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise httpx.ReadTimeout("timeout")

    async def timeout_scenario() -> None:
        async with _make_client(timeout_handler) as client:
            with pytest.raises(WeixinClawbotUnavailable) as exc_info:
                await client.get_updates()
            assert TEST_TOKEN not in str(exc_info.value)

    asyncio.run(timeout_scenario())

    def http_error_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(500, text="internal error")

    async def error_scenario() -> None:
        async with _make_client(http_error_handler) as client:
            with pytest.raises(WeixinClawbotError) as exc_info:
                await client.get_updates()
            assert TEST_TOKEN not in str(exc_info.value)

    asyncio.run(error_scenario())
