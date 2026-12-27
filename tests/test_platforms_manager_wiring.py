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
from aris.platforms.aliases import AliasBook, RuntimeChat
from aris.platforms.config import ChatOverride, MatrixAccount, PlatformsConfig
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


# ---------- 别名簿接线：房间快照 → 别名簿 → send_message 能解析 ----------


def _config(*chats: ChatOverride) -> PlatformsConfig:
    return PlatformsConfig(accounts=[_account()], chats=list(chats))


def test_rooms_callback_rebuilds_book_in_place() -> None:
    """房间快照到了别名簿才有内容，且必须还是 send_message 的 ToolSpec 抓住的那一个对象。"""
    manager = PlatformsManager()
    manager._config = _config()
    manager._book = AliasBook(platform_label="Matrix")
    held_by_tool = manager._book  # 模拟装配时被 ToolSpec 抓住的引用

    manager._on_rooms("main", [RuntimeChat("main", "!r:x", "private", ["小明"])])
    assert manager._book is held_by_tool
    entry = held_by_tool.resolve("Matrix·小明")
    assert entry is not None and (entry.account, entry.chat_id, entry.chat_type) == (
        "main",
        "!r:x",
        "private",
    )

    # 房间改名：新快照到达后旧别名消失
    manager._on_rooms("main", [RuntimeChat("main", "!r:x", "private", ["小红"])])
    assert held_by_tool.resolve("Matrix·小明") is None
    assert held_by_tool.resolve("Matrix·小红") is not None


def test_manual_override_applies_when_rebuilding() -> None:
    manager = PlatformsManager()
    manager._config = _config(ChatOverride(account="main", id="!r:x", type="group", name="老地方"))
    manager._book = AliasBook(platform_label="Matrix")
    manager._on_rooms("main", [RuntimeChat("main", "!r:x", "private", ["小明"])])
    entry = manager._book.resolve("Matrix·老地方")
    assert entry is not None and (entry.chat_type, entry.source) == ("group", "manual")


def test_send_resolves_alias_through_book(monkeypatch: pytest.MonkeyPatch) -> None:
    """只给别名也要能发出去（此前这里直接返回「target 解析未接线」）。"""
    manager = PlatformsManager()
    manager._config = _config()
    manager._book = AliasBook(platform_label="Matrix")
    manager._on_rooms("main", [RuntimeChat("main", "!r:x", "group", ["摸鱼群"])])
    sent: list = []
    monkeypatch.setattr(
        manager,
        "_send_direct",
        lambda account_id, chat_id, text, *, reply_to=None: (
            sent.append((account_id, chat_id, text, reply_to)) or {"ok": True}
        ),
    )

    assert manager.send("Matrix·摸鱼群", "hi") == {"ok": True}
    assert sent == [("main", "!r:x", "hi", None)]

    failed = manager.send("不存在的别名", "hi")
    assert failed["ok"] is False and "不存在的别名" in failed["error"]

    # 调用方已解析过（send_message 工具）：直传账号 + 房间，跳过别名解析
    assert manager.send("随便", "hi", account_id="main", chat_id="!r:x") == {"ok": True}
    assert sent[-1] == ("main", "!r:x", "hi", None)


def test_start_one_wires_rooms_callback(monkeypatch: pytest.MonkeyPatch) -> None:
    """适配器启动时必须挂上房间快照回调，否则别名簿永远没人填。"""
    import aris.platforms.manager as manager_module

    class _FakeAdapter:
        def __init__(self) -> None:
            self.callbacks: dict = {}

        def set_inbound_callback(self, callback) -> None:
            self.callbacks["inbound"] = callback

        def set_rooms_callback(self, callback) -> None:
            self.callbacks["rooms"] = callback

        async def login(self) -> str:
            return "device"

        def bind_loop(self, loop) -> None: ...

        def start_sync(self, loop) -> None: ...

    fake = _FakeAdapter()
    monkeypatch.setattr(manager_module, "create_adapter", lambda account: fake)
    manager = PlatformsManager()
    monkeypatch.setattr(manager, "_submit", lambda coro, *, timeout: coro.close())

    manager._start_one(_account())

    assert fake.callbacks["rooms"] == manager._on_rooms
    assert fake.callbacks["inbound"] == manager._on_inbound


def test_start_reuses_book_held_by_tool_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    """真实装配顺序：tool_specs() 先于 start()；start 不得另建 AliasBook 对象。"""
    cfg = _config()
    monkeypatch.setattr("aris.platforms.manager.load_platforms", lambda: cfg)
    manager = PlatformsManager()
    monkeypatch.setattr(manager, "_ensure_started", lambda: None)
    monkeypatch.setattr(manager, "_start_one", lambda account: None)
    monkeypatch.setattr(manager, "_send_direct", lambda *a, **kw: {"ok": True})
    spec = manager.tool_specs()[0]
    book = manager._book
    assert book is not None

    manager.start()
    assert manager._book is book
    manager._on_rooms("main", [RuntimeChat("main", "!r:x", "private", ["小明"])])
    result = spec.fn(text="在吗", target="Matrix·小明")
    assert result.ok and result.content == "已发送至 Matrix·小明"


def test_send_message_tool_reaches_adapter_through_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    """整条链：房间快照 → 别名簿 → send_message 解析目标 → 适配器发送。

    ToolSpec 在装配时抓住别名簿对象，所以快照必须在**那个对象**上生效。
    """
    from aris.core.tools import ToolContext

    manager = PlatformsManager()
    manager._config = _config()
    spec = manager.tool_specs()[0]
    sent: list = []
    monkeypatch.setattr(
        manager,
        "_send_direct",
        lambda account_id, chat_id, text, *, reply_to=None: (
            sent.append((account_id, chat_id, text)) or {"ok": True}
        ),
    )

    # 还没同步到任何房间：解析不了，但要把「没有可用别名」告诉模型
    before = spec.fn(text="在吗", target="Matrix·摸鱼群", _context=ToolContext())
    assert not before.ok and "目标别名无法解析" in before.content

    manager._on_rooms("main", [RuntimeChat("main", "!r:x", "group", ["摸鱼群"])])
    after = spec.fn(text="在吗", target="Matrix·摸鱼群", _context=ToolContext())
    assert after.ok and after.content == "已发送至 Matrix·摸鱼群"
    assert sent == [("main", "!r:x", "在吗")]


# ---------- 别名簿按账号 / 角色分账，白名单房间过滤 ----------


def test_alias_book_scoped_by_cid_and_whitelist() -> None:
    from aris.core.tools import ToolContext
    from aris.platforms.config import Whitelist

    acc_a = MatrixAccount(
        id="a",
        cid="cidA",
        homeserver="http://localhost:8008",
        user_id="@a:localhost",
        whitelist=Whitelist(enabled=False),
    )
    acc_b = MatrixAccount(
        id="b",
        cid="cidB",
        homeserver="http://localhost:8008",
        user_id="@b:localhost",
        whitelist=Whitelist(enabled=True, allow_rooms=["!allowed:x"]),
    )
    manager = PlatformsManager()
    manager._config = PlatformsConfig(accounts=[acc_a, acc_b], chats=[])
    manager._book = AliasBook(platform_label="Matrix")
    spec = manager.tool_specs()[0]
    sent: list = []
    manager._send_direct = lambda *a, **kw: sent.append((a, kw)) or {"ok": True}  # type: ignore[method-assign]

    manager._on_rooms(
        "a",
        [
            RuntimeChat("a", "!a1:x", "private", ["甲"]),
            RuntimeChat("a", "!a2:x", "private", ["乙"]),
        ],
    )
    manager._on_rooms(
        "b",
        [
            RuntimeChat("b", "!allowed:x", "group", ["白名单群"]),
            RuntimeChat("b", "!blocked:x", "group", ["黑名单群"]),
        ],
    )

    book_a = manager.book_for("cidA")
    book_b = manager.book_for("cidB")
    assert book_a is not None and book_b is not None
    assert book_a.resolve("Matrix·甲") is not None
    assert book_a.resolve("Matrix·白名单群") is None
    assert book_b.resolve("Matrix·白名单群") is not None
    assert book_b.resolve("Matrix·黑名单群") is None
    assert book_b.resolve("Matrix·甲") is None

    # send_message 按 ToolContext.cid 选簿，不能跨角色发送
    ok = spec.fn(text="hi", target="Matrix·白名单群", _context=ToolContext(cid="cidB"))
    assert ok.ok and sent[-1][0][1] == "!allowed:x"
    cross = spec.fn(text="hi", target="Matrix·甲", _context=ToolContext(cid="cidB"))
    assert not cross.ok and "目标别名无法解析" in cross.content
