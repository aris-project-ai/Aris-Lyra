"""S9 接线：私聊判定 / 房间快照 / m.direct（nio 房间对象用替身，不连真网）。

背景：这些函数早就写好了，但同步循环从没调用过——入站 chat_type 写死 "group"、
display_name 恒为空、别名簿恒为空。本文件守住判定规则本身（§4.4）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from aris.platforms.adapters.matrix.naming import (
    absorb_direct_rooms,
    is_private,
    joined_count,
    room_runtime,
)

BOT = "@bot:x"


def _user(display_name: str = "", *, invited: bool = False) -> SimpleNamespace:
    return SimpleNamespace(display_name=display_name, invited=invited)


def _room(
    room_id: str = "!r:x",
    *,
    name: str | None = None,
    canonical_alias: str | None = None,
    users: dict | None = None,
    summary: Any | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        room_id=room_id,
        own_user_id=BOT,
        name=name,
        canonical_alias=canonical_alias,
        users={} if users is None else users,
        summary=summary,
        messages={},
    )


# ---------- 私聊判定 ----------


def test_room_listed_in_m_direct_is_private() -> None:
    """优先读 m.direct：房间在「用户 → 房间列表」里就是私聊，不看成员数。"""
    room = _room(users={BOT: _user(), "@a:x": _user(), "@b:x": _user(), "@c:x": _user()})
    assert not is_private(room, bot_user_id=BOT, direct_rooms=set())
    assert is_private(room, bot_user_id=BOT, direct_rooms={"!r:x"})


def test_two_joined_members_fall_back_to_private() -> None:
    """没有 m.direct 记录：joined 成员恰好 2 人（机器人 + 对方）判为私聊。"""
    dm = _room(users={BOT: _user(), "@alice:x": _user("小明")})
    group = _room(users={BOT: _user(), "@alice:x": _user(), "@bob:x": _user()})
    alone = _room(users={BOT: _user()})
    assert is_private(dm, bot_user_id=BOT, direct_rooms=set())
    assert not is_private(group, bot_user_id=BOT, direct_rooms=set())
    assert not is_private(alone, bot_user_id=BOT, direct_rooms=set())


def test_invited_members_are_not_counted_as_joined() -> None:
    """nio 的 member_count 把 invited 也算进去；「恰好 2 人」只数 joined。"""
    room = _room(users={BOT: _user(), "@alice:x": _user(), "@bob:x": _user(invited=True)})
    assert joined_count(room) == 2
    assert is_private(room, bot_user_id=BOT, direct_rooms=set())


def test_summary_count_wins_over_known_users() -> None:
    """有房间摘要时以摘要为准（成员表可能还没同步全）。"""
    room = _room(
        users={BOT: _user(), "@alice:x": _user()},
        summary=SimpleNamespace(joined_member_count=7),
    )
    assert joined_count(room) == 7
    assert not is_private(room, bot_user_id=BOT, direct_rooms=set())


# ---------- 房间快照 ----------


def test_group_snapshot_candidates_in_priority_order() -> None:
    room = _room(
        name="摸鱼群",
        users={BOT: _user(), "@alice:x": _user("小明"), "@bob:x": _user("小红")},
    )
    chat = room_runtime(room, account="main", bot_user_id=BOT, direct_rooms=set())
    assert chat.chat_type == "group"
    assert chat.candidates[0] == "摸鱼群"
    assert chat.candidates[-1] == "r"  # 兜底：room_id 本地部分


def test_private_snapshot_starts_with_the_other_user() -> None:
    """私聊的自动名取对方：displayname → user_id 本地部分 → room_id 本地部分。"""
    room = _room(users={BOT: _user("机器人"), "@alice:x": _user("小明")})
    chat = room_runtime(room, account="main", bot_user_id=BOT, direct_rooms=set())
    assert (chat.account, chat.chat_id, chat.chat_type) == ("main", "!r:x", "private")
    assert chat.candidates[:2] == ["小明", "alice"]


def test_nameless_group_still_has_candidates() -> None:
    """没有任何名字的群也有候选：别名簿不会因为「取不到名」而漏掉它。"""
    room = _room(users={BOT: _user(), "@alice:x": _user(), "@bob:x": _user()})
    chat = room_runtime(room, account="main", bot_user_id=BOT, direct_rooms=set())
    # 成员名拼接在前，room_id 本地部分兜底
    assert chat.candidates == ["bot+alice+bob", "r"]


# ---------- m.direct ----------


def test_absorb_direct_rooms_reports_change_and_replaces() -> None:
    rooms: set[str] = set()
    first = SimpleNamespace(type="m.direct", content={"@a:x": ["!dm1:x", "!dm2:x"]})
    assert absorb_direct_rooms([first], rooms)
    assert rooms == {"!dm1:x", "!dm2:x"}
    # 内容相同不算变化
    assert not absorb_direct_rooms([first], rooms)
    # m.direct 永远是完整映射：整体替换，不是累加
    shrunk = SimpleNamespace(type="m.direct", content={"@a:x": ["!dm1:x"]})
    assert absorb_direct_rooms([shrunk], rooms)
    assert rooms == {"!dm1:x"}


def test_absorb_direct_rooms_ignores_other_account_data() -> None:
    rooms = {"!dm1:x"}
    other = SimpleNamespace(type="m.push_rules", content={"global": {}})
    assert not absorb_direct_rooms([other], rooms)
    assert not absorb_direct_rooms(None, rooms)
    assert rooms == {"!dm1:x"}
