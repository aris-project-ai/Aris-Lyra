"""T9b：微信 ClawBot 适配器入站归一、出站 context_token 与凭据持久化测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from aris.infra import paths
from aris.platforms.adapters.weixin_clawbot.adapter import WeixinClawbotAdapter, message_text
from aris.platforms.adapters.weixin_clawbot.client import WeixinClawbotClient
from aris.platforms.adapters.weixin_clawbot.login import LoginCredentials
from aris.platforms.config import parse_platforms
from aris.platforms.contract import Inbound, Outbound
from aris.platforms.login_service import _persist_credentials
from aris.platforms.state import load_state


def _account() -> Any:
    return parse_platforms(
        {"accounts": [{"id": "wx1", "type": "weixin_clawbot", "name": "微信主号", "cid": "c1"}]}
    ).accounts[0]


def test_message_text_mapping() -> None:
    """文本 / 语音转写 / 媒体占位 / 未知类型均不静默吞。"""
    items = [
        {"type": 1, "text_item": {"text": "你好"}},
        {"type": 3, "voice_item": {"text": "语音转写"}},
        {"type": 3, "voice_item": {}},
        {"type": 2},
        {"type": 4},
        {"type": 5},
        {"type": 99},
    ]
    assert message_text(items) == "\n".join(
        ["你好", "语音转写", "[语音]", "[图片]", "[文件]", "[视频]", "[未支持的消息]"]
    )


def test_adapter_inbound_updates_context_token() -> None:
    """入站更新 context_token，产出私聊 Inbound 与别名候选。"""
    adapter = WeixinClawbotAdapter(_account())
    inbound_seen: list[Inbound] = []
    rooms_seen: list[Any] = []
    adapter.set_inbound_callback(inbound_seen.append)
    adapter.set_rooms_callback(lambda acc, chats: rooms_seen.extend(chats))
    adapter._handle_one(
        {
            "from_user_id": "wx-user-1",
            "context_token": "ctx-1",
            "message_id": "mid-1",
            "create_time_ms": 1700000000000,
            "item_list": [{"type": 1, "text_item": {"text": "在吗"}}],
        }
    )
    assert adapter.context_tokens["wx-user-1"] == "ctx-1"
    assert len(inbound_seen) == 1
    assert inbound_seen[0].text == "在吗"
    assert inbound_seen[0].chat.chat_type == "private"
    assert inbound_seen[0].event_id == "mid-1"
    assert rooms_seen and rooms_seen[0].chat_id == "wx-user-1"


def test_adapter_send_requires_context_token() -> None:
    adapter = WeixinClawbotAdapter(_account())
    result = asyncio.run(adapter._async_send(Outbound(account="wx1", chat_id="u1", text="hi")))
    assert not result.ok
    assert "context_token" in (result.error or "")


def test_adapter_send_with_context_token_no_message_id() -> None:
    """发送带 context_token 与唯一 client_id；按 ret 判成功，不要求 message_id。"""
    captured: list[dict[str, Any]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"ret": 0, "errmsg": ""})

    adapter = WeixinClawbotAdapter(_account())
    adapter.client = WeixinClawbotClient(
        bot_token="secret-token", transport=httpx.MockTransport(handler)
    )
    adapter.context_tokens["u1"] = "ctx-1"
    result = asyncio.run(adapter._async_send(Outbound(account="wx1", chat_id="u1", text="你好")))
    assert result.ok
    assert result.event_id == ""
    msg = captured[0]["msg"]
    assert msg["context_token"] == "ctx-1"
    assert msg["to_user_id"] == "u1"
    assert msg["client_id"]
    assert msg["item_list"] == [{"type": 1, "text_item": {"text": "你好"}}]


def test_persist_credentials_separates_secret_and_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """bot_token 只进 secrets.toml（0600），状态文件不含 token。"""
    monkeypatch.setattr(paths, "config_dir", lambda: tmp_path / "config")
    monkeypatch.setattr(paths, "state_dir", lambda: tmp_path / "state")
    creds = LoginCredentials(
        bot_token="top-secret-token",
        ilink_bot_id="bot-1",
        baseurl="https://ilinkai.weixin.qq.com",
        ilink_user_id="user-1",
    )
    _persist_credentials("wx1", creds)
    secrets_text = (tmp_path / "config" / "secrets.toml").read_text(encoding="utf-8")
    state = load_state("wx1", platform_type="weixin_clawbot")
    assert "top-secret-token" in secrets_text
    assert "top-secret-token" not in json.dumps(state, ensure_ascii=False)
    assert state["ilink_bot_id"] == "bot-1"
    assert state["status"] == "connecting"
