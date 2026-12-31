"""T9a：platforms 按账号类型通用化（配置 / 状态 / 别名 / 入站 platform）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aris.platforms.aliases import AliasBook, build_book
from aris.platforms.config import parse_platforms, platform_label
from aris.platforms.state import load_state, save_state, state_path


def test_parse_weixin_account_without_matrix_fields() -> None:
    """微信账号无需 homeserver / user_id；未知类型报错。"""
    cfg = parse_platforms(
        {"accounts": [{"id": "wx1", "type": "weixin_clawbot", "name": "微信主号", "cid": "c1"}]}
    )
    acc = cfg.accounts[0]
    assert acc.type == "weixin_clawbot"
    assert platform_label(acc) == "微信"
    with pytest.raises(Exception, match="平台类型未知"):
        parse_platforms({"accounts": [{"id": "bad", "type": "discord"}]})
    with pytest.raises(Exception, match="缺少 homeserver"):
        parse_platforms({"accounts": [{"id": "m1", "type": "matrix"}]})


def test_state_isolated_by_platform_type(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """同一账号不同平台类型的状态分文件落盘。"""
    from aris.infra import paths

    monkeypatch.setattr(paths, "state_dir", lambda: tmp_path)
    save_state("wx1", {"status": "connected"}, platform_type="weixin_clawbot")
    save_state("wx1", {"status": "failed"}, platform_type="matrix")
    assert state_path("wx1", platform_type="weixin_clawbot").name == "weixin_clawbot.json"
    assert load_state("wx1", platform_type="weixin_clawbot")["status"] == "connected"
    assert load_state("wx1", platform_type="matrix")["status"] == "failed"


def test_alias_book_uses_per_account_platform_label() -> None:
    """同一角色的别名簿按账号取短名（Matrix / 微信）。"""
    cfg = parse_platforms(
        {
            "accounts": [
                {
                    "id": "m1",
                    "type": "matrix",
                    "homeserver": "http://hs",
                    "user_id": "@b:hs",
                    "cid": "c1",
                },
                {"id": "wx1", "type": "weixin_clawbot", "cid": "c1"},
            ]
        }
    )
    labels = {a.id: platform_label(a) for a in cfg.accounts}
    book = build_book(
        platform_label="Matrix",
        platform_labels=labels,
        config=cfg,
        runtime_chats=[
            type(
                "RC",
                (),
                {
                    "account": "m1",
                    "chat_id": "!r:hs",
                    "chat_type": "private",
                    "candidates": ["阿丽丝"],
                },
            )(),
            type(
                "RC",
                (),
                {
                    "account": "wx1",
                    "chat_id": "wx-user-1",
                    "chat_type": "private",
                    "candidates": ["开发者"],
                },
            )(),
        ],
    )
    assert "Matrix·阿丽丝" in book.entries
    assert "微信·开发者" in book.entries
    assert book.label_for("wx1") == "微信"


def test_inbound_platform_uses_account_label(monkeypatch: pytest.MonkeyPatch) -> None:
    """入站 InboundMessage.platform 取账号平台短名，不再写死 matrix。"""
    from aris.platforms import inbound
    from aris.platforms.contract import ChatRef, Inbound

    cfg = parse_platforms(
        {
            "accounts": [
                {
                    "id": "wx1",
                    "type": "weixin_clawbot",
                    "cid": "c1",
                    "whitelist": {"enabled": False},
                }
            ]
        }
    )
    acc = cfg.accounts[0]
    received: list[Any] = []
    monkeypatch.setattr(
        inbound, "bus_chat_submit", lambda msg: received.append(msg) or {"accepted": True}
    )
    inbound.deliver(
        inbound=Inbound(
            account="wx1",
            chat=ChatRef(
                account="wx1", chat_id="wx-user-1", chat_type="private", display_name="开发者"
            ),
            sender="wx-user-1",
            sender_name="开发者",
            text="你好",
            event_id="evt-1",
        ),
        account=acc,
        config=cfg,
        book=AliasBook(platform_labels={"wx1": "微信"}),
    )
    assert received and received[0].platform == "微信"
