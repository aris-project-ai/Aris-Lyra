"""S9 修复回归：manager 入站接线（config / 异常隔离 / 未加载降级）。

背景：`PlatformsManager._on_inbound` 用过 `self._config`，但全文从未赋值过它
（只赋了 `_book`）——真实 Matrix 来消息时第一条就是 AttributeError，且抛在
owner 线程回调里，adapter 不兜。旧测试只覆盖 `deliver()` 本身，没测这条接线，
所以 927 passed 也照样漏掉。本文件断言的是接线可见性，不是 deliver 逻辑。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import aris.core.bus as bus
from aris.platforms.aliases import AliasBook
from aris.platforms.config import MatrixAccount, PlatformsConfig
from aris.platforms.manager import PlatformsManager


def _account() -> MatrixAccount:
    return MatrixAccount(
        id="main",
        homeserver="http://localhost:8008",
        user_id="@bot:localhost",
        cid="cid1",
        whitelist=SimpleNamespace(enabled=False, allow_users=[], allow_rooms=[]),
        gate_defaults=SimpleNamespace(private="always", group="always", probability=1.0),
    )


def _inbound() -> SimpleNamespace:
    """最小 Inbound：只填 manager 会读的字段。"""
    return SimpleNamespace(
        account="main",
        event_id="$e1",
        sender="@u:localhost",
        sender_name="小明",
        text="hi",
        occurred_at=None,
        is_mention=False,
        is_reply_to_bot=False,
        chat=SimpleNamespace(chat_id="!r:x", chat_type="private", display_name="小明"),
    )


def test_config_none_drops_inbound_without_raising() -> None:
    """未 start（配置没加载）时：入站被丢弃、记 error，不抛给 owner 线程。"""
    manager = PlatformsManager()
    manager._accounts["main"] = _account()
    assert manager._config is None and manager._book is None

    manager._on_inbound(_inbound())  # 不抛异常即为通过


def test_start_stores_config_and_book(monkeypatch: pytest.MonkeyPatch) -> None:
    """start() 必须把 config 与 book 存到实例上（否则 _on_inbound 永远拿到 None）。"""
    cfg = PlatformsConfig(accounts=[], chats=[])
    monkeypatch.setattr("aris.platforms.manager.load_platforms", lambda: cfg)

    manager = PlatformsManager()
    monkeypatch.setattr(manager, "_ensure_started", lambda: None)  # 不起 owner 线程
    manager.start()
    assert manager._config is cfg
    assert isinstance(manager._book, AliasBook)


def test_deliver_exception_is_contained(monkeypatch: pytest.MonkeyPatch) -> None:
    """deliver 抛异常时只丢这一条，不冒泡到 adapter / 同步循环。"""
    manager = PlatformsManager()
    manager._accounts["main"] = _account()
    manager._config = PlatformsConfig(accounts=[], chats=[])
    manager._book = AliasBook(platform_label="Matrix")

    def boom(**kwargs):
        raise RuntimeError("deliver 炸了")

    monkeypatch.setattr("aris.platforms.inbound.deliver", boom)
    manager._on_inbound(_inbound())  # 不抛异常即为通过


def test_inbound_reaches_chat_submit(monkeypatch: pytest.MonkeyPatch) -> None:
    """正常入站应真的走到 chat.submit（断言没有消息被吞）。"""
    submitted: list = []

    def fake_call(name: str, *args, **kwargs):
        if name == "chat.submit":
            submitted.append(args[0])
            return SimpleNamespace(accepted=True, reason="", batch_id="b1")
        return None

    monkeypatch.setattr(bus, "call", fake_call)
    monkeypatch.setattr(bus, "has_service", lambda name: name in ("chat.submit", "chat.control"))

    manager = PlatformsManager()
    manager._accounts["main"] = _account()
    manager._config = PlatformsConfig(accounts=[], chats=[])
    manager._book = AliasBook(platform_label="Matrix")

    manager._on_inbound(_inbound())
    assert len(submitted) == 1, "入站没有被投递到 chat.submit"
    assert submitted[0].cid == "cid1"
