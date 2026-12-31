"""S9-T5：入站准入口（白名单 / 门控 / # 拦截 / 别名 label）。"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from aris.platforms.aliases import AliasBook
from aris.platforms.contract import Inbound
from aris.platforms.inbound import deliver
from aris.service.chat import control as bus_chat_control
from aris.service.chat import submit as bus_chat_submit


class FakeBus:
    """拦 chat.submit / chat.control。"""

    def __init__(self) -> None:
        self.submitted: list = []
        self.controls: list = []

    def submit(self, message):
        self.submitted.append(message)
        return SimpleNamespace(accepted=True, reason="", batch_id="b1")

    def control(self, cid: str, name: str, arg: str = ""):
        self.controls.append((cid, name, arg))
        if name not in ("new", "new-s", "model"):
            # 对齐真实 chat.control：未命中指令表 raise ValueError（= 剥前缀普通消息）
            raise ValueError("非控制项命令：/#" + str(name))
        return SimpleNamespace(accepted=True)


@pytest.fixture()
def fake_bus() -> Iterator[FakeBus]:
    fake = FakeBus()
    with bus_chat_submit.override(fake.submit), bus_chat_control.override(fake.control):
        yield fake


def _acc(**kw):
    base: dict = {
        "id": "main",
        "whitelist": SimpleNamespace(enabled=False, allow_users=[], allow_rooms=[]),
        "gate_defaults": SimpleNamespace(private="always", group="only_trigger", probability=1.0),
        "cid": "cid1",
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _inbound(**kw):
    base: dict = {
        "account": "main",
        "chat": SimpleNamespace(
            account="main", chat_id="!r1:x", chat_type="group", display_name=""
        ),
        "sender": "@bob:x",
        "sender_name": "bob",
        "text": "你好",
        "event_id": "$e1",
        "occurred_at": None,
        "is_mention": False,
        "is_reply_to_bot": False,
        "raw": {},
    }
    base.update(kw)
    return Inbound(**base)


def _config(chats=None):
    return SimpleNamespace(accounts=[], chats=chats or [], allow_mention=True, allow_quote=True)


def test_whitelist_blocks(fake_bus: FakeBus) -> None:
    acc = _acc(whitelist=SimpleNamespace(enabled=True, allow_users=["@alice:x"], allow_rooms=[]))
    r = deliver(inbound=_inbound(), account=acc, config=_config(), book=AliasBook())
    assert r["accepted"] is False and r["reason"] == "whitelist"


def test_only_trigger_blocks_group_chat(fake_bus: FakeBus) -> None:
    r = deliver(inbound=_inbound(), account=_acc(), config=_config(), book=AliasBook())
    assert r["accepted"] is False and r["reason"] == "gated"


def test_mention_passes(fake_bus: FakeBus) -> None:
    r = deliver(
        inbound=_inbound(is_mention=True), account=_acc(), config=_config(), book=AliasBook()
    )
    assert r["accepted"] is True
    assert fake_bus.submitted[0].trigger == "mention"


def test_private_always(fake_bus: FakeBus) -> None:
    ib = _inbound(
        chat=SimpleNamespace(account="main", chat_id="!pm:x", chat_type="private", display_name="")
    )
    r = deliver(inbound=ib, account=_acc(), config=_config(), book=AliasBook())
    assert r["accepted"] is True


def test_slash_control_intercepted(fake_bus: FakeBus) -> None:
    r = deliver(inbound=_inbound(text="/#new"), account=_acc(), config=_config(), book=AliasBook())
    assert r["reason"] == "control"
    assert "尚未就绪" in r["reply"]
    assert not fake_bus.submitted and not fake_bus.controls  # 平台控制项直答、不进模型与历史


def test_slash_help_replies_without_model_or_history(fake_bus: FakeBus) -> None:
    """`/#help` 与 TUI 一致：直答指令表，不进模型、不调 chat.control。"""
    r = deliver(inbound=_inbound(text="/#help"), account=_acc(), config=_config(), book=AliasBook())
    assert r["accepted"] is True and r["reason"] == "control"
    assert "/#new-s" in r["reply"]
    assert not fake_bus.submitted and not fake_bus.controls


def test_slash_unrecognized_strips(fake_bus: FakeBus) -> None:
    r = deliver(
        inbound=_inbound(text="/#hello 你好"), account=_acc(), config=_config(), book=AliasBook()
    )
    assert r["trigger"] == "slash"
    assert fake_bus.submitted, "submitted 为空"
    assert fake_bus.submitted[0].text == "hello 你好"


def test_alias_used_as_chat_label(fake_bus: FakeBus) -> None:
    book = AliasBook()
    book.register(
        account="main",
        account_display="主",
        chat_id="!r1:x",
        chat_type="group",
        manual_name="摸鱼群",
    )
    deliver(
        inbound=_inbound(text="hi", is_mention=True), account=_acc(), config=_config(), book=book
    )
    assert fake_bus.submitted[0].chat_label == "Matrix·摸鱼群"


def test_chats_type_override_applies_to_gating_and_submit(fake_bus: FakeBus) -> None:
    """`[[chats]].type` 手工覆盖同步判出的聊天类型（§4.4 私聊判定）。"""
    # 同步判成 group：没有 mention / 触发词，被 only_trigger 挡下
    gated = deliver(inbound=_inbound(), account=_acc(), config=_config(), book=AliasBook())
    assert gated["reason"] == "gated"

    override = SimpleNamespace(
        account="main", id="!r1:x", type="private", name="", gate=None, probability=None
    )
    r = deliver(inbound=_inbound(), account=_acc(), config=_config([override]), book=AliasBook())
    assert r["accepted"] is True
    assert fake_bus.submitted[0].chat_type == "private"
