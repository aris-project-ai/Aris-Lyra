"""S9-T2：Matrix 事件解析 / 回放窗口 / 门控配置（事件 fixture，不连真网）。"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from aris.platforms.adapters.matrix import events
from aris.platforms.config import GATES, parse_platforms


def _room(room_id: str = "!r1:x") -> SimpleNamespace:
    """nio MatrixRoom 的最小替身（messages/users 属性）。"""
    room = SimpleNamespace(room_id=room_id, users={}, messages={}, name=None, canonical_alias=None)
    return room


def _event(body: str, *, sender: str = "@bob:x", mentions_bot: bool = False, ts: int | None = None):
    """真 RoomMessageText 实例（events.to_inbound 是 isinstance 门禁）。"""
    from nio import RoomMessageText

    content: dict = {"msgtype": "m.text", "body": body}
    if mentions_bot:
        content["m.mentions"] = {"user_ids": ["@aris:x"]}
    source = {
        "content": content,
        "event_id": "$ev_" + body[:6],
        "sender": sender,
        "origin_server_ts": ts if ts is not None else int(time.time() * 1000),
        "type": "m.room.message",
        "room_id": "!r1:x",
    }
    return RoomMessageText.from_dict(source)


def _account() -> SimpleNamespace:
    return SimpleNamespace(id="main", user_id="@aris:x", offline_replay_minutes=60)


def test_to_inbound_text() -> None:
    room = _room()
    inbound = events.to_inbound(
        room,
        _event("你好"),
        account="main",
        bot_user_id="@aris:x",
        chat_type="group",
    )
    assert inbound is not None
    assert inbound.text == "你好"
    assert inbound.chat.chat_id == "!r1:x"
    assert inbound.chat.chat_type == "group"
    assert inbound.sender_name == "bob"  # user_id 本地部分回退


def test_to_inbound_mention_flag() -> None:
    inbound = events.to_inbound(
        _room(),
        _event("@aris 在吗", mentions_bot=True),
        account="main",
        bot_user_id="@aris:x",
        chat_type="group",
    )
    assert inbound is not None and inbound.is_mention


def test_to_inbound_unknown_event_returns_none() -> None:
    from nio import UnknownBadEvent

    assert (
        events.to_inbound(
            _room(),
            UnknownBadEvent({}),
            account="main",
            bot_user_id="@aris:x",
            chat_type="group",
        )
        is None
    )


def test_to_inbound_non_text_returns_none() -> None:
    # v1 只处理文本事件（图片由 media 层落盘后再转）
    room = _room()
    media = SimpleNamespace(
        body="pic.png",
        sender="@bob:x",
        event_id="$m1",
        server_timestamp=int(time.time() * 1000),
        source={},
    )
    assert (
        events.to_inbound(
            room,
            media,
            account="main",
            bot_user_id="@aris:x",
            chat_type="group",
        )
        is None
    )


def test_sync_replay_window() -> None:
    """超出 offline_replay_minutes 的事件被窗口过滤（origin_server_ts 口径）。"""
    from aris.platforms.adapters.matrix.sync import _too_old

    account = _account()
    now_ms = int(time.time() * 1000)
    assert not _too_old(SimpleNamespace(server_timestamp=now_ms), account.offline_replay_minutes)
    old = now_ms - 61 * 60 * 1000  # 61 分钟前（窗口 60）
    assert _too_old(SimpleNamespace(server_timestamp=old), account.offline_replay_minutes)
    # 0 = 完全不回放
    assert _too_old(SimpleNamespace(server_timestamp=now_ms), 0)


def test_gate_enum() -> None:
    assert "probability" in GATES and "decision_batch" in GATES and "always" in GATES


def test_parse_platforms_full() -> None:
    cfg = parse_platforms(
        {
            "allow_mention": True,
            "accounts": [
                {
                    "id": "main",
                    "homeserver": "http://localhost:8008",
                    "user_id": "@aris_test:localhost",
                    "access_token_env": "MATRIX_MAIN_TOKEN",
                    "whitelist": {"enabled": True, "allow_users": ["@bob:x"]},
                    "gate_defaults": {
                        "private": "always",
                        "group": "only_trigger",
                        "probability": 0.3,
                    },
                }
            ],
            "chats": [
                {
                    "account": "main",
                    "id": "!r1:x",
                    "type": "group",
                    "name": "摸鱼群",
                    "gate": "always",
                }
            ],
        }
    )
    acc = cfg.accounts[0]
    assert acc.whitelist.allow_users == ["@bob:x"]
    assert acc.gate_defaults.probability == 0.3
    assert cfg.chats[0].name == "摸鱼群" and cfg.chats[0].gate == "always"


def test_parse_platforms_rejects_bad_gate() -> None:
    with pytest.raises(Exception, match="门控档位非法"):
        parse_platforms(
            {
                "accounts": [
                    {
                        "id": "main",
                        "homeserver": "http://x",
                        "user_id": "@a:x",
                        "gate_defaults": {"private": "nonsense"},
                    }
                ],
            }
        )


def test_parse_platforms_rejects_unknown_chat_account() -> None:
    with pytest.raises(Exception, match="account 不存在"):
        parse_platforms(
            {
                "accounts": [{"id": "main", "homeserver": "http://x", "user_id": "@a:x"}],
                "chats": [{"account": "ghost", "id": "!r1:x"}],
            }
        )
