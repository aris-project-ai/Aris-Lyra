"""S9-T4：别名簿（生成/撞车/解析）与白名单判定。"""

from __future__ import annotations

from types import SimpleNamespace

from aris.platforms.aliases import (
    AliasBook,
    RuntimeChat,
    build_book,
    whitelist_allows,
)
from aris.platforms.config import ChatOverride, MatrixAccount, PlatformsConfig


def _book() -> AliasBook:
    return AliasBook(platform_label="Matrix")


class TestAliasBook:
    def test_register_auto_name(self) -> None:
        book = _book()
        alias = book.register(
            account="main",
            account_display="主 Matrix",
            chat_id="!r1:x",
            chat_type="group",
            auto_candidates=["摸鱼群"],
        )
        assert alias == "Matrix·摸鱼群", alias

    def test_manual_name_wins(self) -> None:
        book = _book()
        alias = book.register(
            account="main",
            account_display="主",
            chat_id="!r1:x",
            chat_type="group",
            manual_name="手填名",
            auto_candidates=["自动名"],
        )
        assert alias == "Matrix·手填名", alias

    def test_collision_adds_account_display(self) -> None:
        book = _book()
        book.register(
            account="main",
            account_display="主",
            chat_id="!r1:x",
            chat_type="group",
            manual_name="摸鱼群",
        )
        alias2 = book.register(
            account="alt",
            account_display="小号",
            chat_id="!r2:x",
            chat_type="group",
            manual_name="摸鱼群",
        )
        assert alias2 == "Matrix·摸鱼群（小号）", alias2

    def test_collision_twice_adds_chat_id(self) -> None:
        book = _book()
        book.register(
            account="a",
            account_display="小号",
            chat_id="!r1:x",
            chat_type="group",
            manual_name="同名",
        )
        book.register(
            account="b",
            account_display="小号",
            chat_id="!r2:x",
            chat_type="group",
            manual_name="同名",
        )
        alias3 = book.register(
            account="c",
            account_display="小号",
            chat_id="!r3:x",
            chat_type="group",
            manual_name="同名",
        )
        assert alias3 == "Matrix·同名（!r3:x）", alias3

    def test_same_chat_id_idempotent(self) -> None:
        book = _book()
        a1 = book.register(
            account="main",
            account_display="主",
            chat_id="!r1:x",
            chat_type="group",
            manual_name="摸鱼群",
        )
        a2 = book.register(
            account="main",
            account_display="主",
            chat_id="!r1:x",
            chat_type="group",
            manual_name="摸鱼群",
        )
        assert a1 == a2

    def test_resolve_case_insensitive(self) -> None:
        book = _book()
        book.register(
            account="main",
            account_display="主",
            chat_id="!r1:x",
            chat_type="group",
            manual_name="摸鱼群",
        )
        entry = book.resolve("matrix·摸鱼群")
        assert entry is not None and entry.chat_id == "!r1:x"
        assert book.resolve("不存在") is None

    def test_no_candidates_returns_none(self) -> None:
        book = _book()
        assert (
            book.register(
                account="main",
                account_display="主",
                chat_id="!r1:x",
                chat_type="group",
                auto_candidates=[],
            )
            is None
        )


def test_whitelist_disabled_allows_all() -> None:
    wl = SimpleNamespace(enabled=False, allow_users=[], allow_rooms=[])
    assert whitelist_allows(whitelist=wl, chat_id="!r1:x", sender="@any:x")


def test_whitelist_room_or_user() -> None:
    wl = SimpleNamespace(enabled=True, allow_users=["@bob:x"], allow_rooms=["!room:x"])
    assert whitelist_allows(whitelist=wl, chat_id="!room:x", sender="@evil:x")
    assert whitelist_allows(whitelist=wl, chat_id="!other:x", sender="@bob:x")
    assert not whitelist_allows(whitelist=wl, chat_id="!other:x", sender="@evil:x")


# ---------- build_book：配置 + 同步到的房间 → 别名簿 ----------


def _config(*chats: ChatOverride) -> PlatformsConfig:
    return PlatformsConfig(
        accounts=[
            MatrixAccount(id="main", homeserver="http://hs", user_id="@bot:hs", name="主号"),
            MatrixAccount(id="alt", homeserver="http://hs", user_id="@bot2:hs"),
        ],
        chats=list(chats),
    )


def test_build_book_uses_runtime_candidates_per_account() -> None:
    """每个房间只挂在自己的账号下，聊天类型跟着同步快照走。"""
    book = build_book(
        platform_label="Matrix",
        config=_config(),
        runtime_chats=[
            RuntimeChat("main", "!g:hs", "group", ["摸鱼群"]),
            RuntimeChat("alt", "!pm:hs", "private", ["小明", "alice"]),
        ],
    )
    group = book.resolve("Matrix·摸鱼群")
    assert group is not None and (group.account, group.chat_id, group.chat_type) == (
        "main",
        "!g:hs",
        "group",
    )
    private = book.resolve("Matrix·小明")
    assert private is not None and (private.account, private.chat_type, private.source) == (
        "alt",
        "private",
        "auto",
    )


def test_build_book_manual_name_and_type_override_win() -> None:
    """`[[chats]].name` 优先于运行时自动名，`[[chats]].type` 覆盖同步判出的类型。"""
    book = build_book(
        platform_label="Matrix",
        config=_config(ChatOverride(account="main", id="!g:hs", type="private", name="老地方")),
        runtime_chats=[RuntimeChat("main", "!g:hs", "group", ["摸鱼群"])],
    )
    entry = book.resolve("Matrix·老地方")
    assert entry is not None and (entry.chat_type, entry.source) == ("private", "manual")
    assert book.resolve("Matrix·摸鱼群") is None


def test_build_book_skips_rooms_without_any_candidate() -> None:
    book = build_book(
        platform_label="Matrix",
        config=_config(),
        runtime_chats=[RuntimeChat("main", "", "group", [])],
    )
    assert book.candidates() == []
