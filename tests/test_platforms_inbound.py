"""S9-T5：入站准入口（白名单 / 门控 / # 拦截 / 别名 label）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import aris.core.bus as bus
from aris.platforms.aliases import AliasBook
from aris.platforms.contract import Inbound
from aris.platforms.inbound import deliver


class FakeBus:
    """拦 chat.submit / chat.control；放行 has_service。"""

    def __init__(self) -> None:
        self.submitted: list = []
        self.controls: list = []

    def call(self, name: str, *args, **kw):
        if name == "chat.submit":
            self.submitted.append(args[0])
            return SimpleNamespace(accepted=True, reason="", batch_id="b1")
        if name == "chat.control":
            self.controls.append(args)
            name_arg = args[1] if len(args) > 1 else ""  # self 占位：args=(cid, name, arg)
            if name_arg not in ("new", "new-s", "model"):
                # 对齐真实 chat.submit_control：未命中指令表 raise ValueError（= 剥前缀普通消息）
                raise ValueError("非控制项命令：/#" + str(name_arg))
            return SimpleNamespace(accepted=True)
        return None

    def has_service(self, name: str) -> bool:
        return name in ("chat.submit", "chat.control", "loop.run", "store.ready")


@pytest.fixture()
def fake_bus(monkeypatch: pytest.MonkeyPatch) -> FakeBus:
    fake = FakeBus()
    monkeypatch.setattr(bus, "call", fake.call)
    monkeypatch.setattr(bus, "has_service", fake.has_service)
    return fake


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
    assert fake_bus.controls[0][1] == "new"
    assert not fake_bus.submitted  # 命令不进模型


def test_slash_unrecognized_strips(fake_bus: FakeBus) -> None:
    r = deliver(
        inbound=_inbound(text="/#hello 你好"), account=_acc(), config=_config(), book=AliasBook()
    )
    assert r["trigger"] == "slash"
    import aris.core.bus as _b

    print("has_service 身份:", _b.has_service)
    print("has_service(chat.control) 现值:", _b.has_service("chat.control"))
    print("REASON:", r["reason"], "| SUBMITTED:", len(fake_bus.submitted))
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
