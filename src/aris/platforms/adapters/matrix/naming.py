"""房间 → 运行时信息（§4.4 私聊判定与别名优先级链；平台无关的拼接在 aliases.py）。

本模块只做「从一个 nio 房间对象读出聊天类型与候选名」，不碰配置：手填名与
`[[chats]].type` 覆盖在 `aliases.build_book` / `inbound.deliver` 里套用。
"""

from __future__ import annotations

from typing import Any

from ...aliases import RuntimeChat


def absorb_direct_rooms(events: Any, direct_rooms: set[str]) -> bool:
    """把同步响应里的 `m.direct` 账号数据并进「私聊房间」集合；有变化才返回 True。

    `m.direct` 的内容始终是完整的「用户 → 房间列表」，所以整体替换。首同步带全量，
    之后只有增量——集合要自己维护并落盘，重启带着 `since` 续传时不会再收到全量。
    """
    changed = False
    for event in events or []:
        if getattr(event, "type", "") != "m.direct":
            continue
        content = getattr(event, "content", None) or {}
        fresh = {
            str(room) for rooms in content.values() if isinstance(rooms, list) for room in rooms
        }
        if fresh != direct_rooms:
            direct_rooms.clear()
            direct_rooms.update(fresh)
            changed = True
    return changed


def joined_count(room: Any) -> int:
    """房间内 joined 成员数：优先房间摘要，没有就数已知成员（不含仅被邀请的）。

    不用 `MatrixRoom.member_count`：它把 invited 也算进去了。
    """
    joined = getattr(getattr(room, "summary", None), "joined_member_count", None)
    if isinstance(joined, int):
        return joined
    users = getattr(room, "users", None) or {}
    return sum(1 for user in users.values() if not getattr(user, "invited", False))


def is_private(room: Any, *, bot_user_id: str, direct_rooms: set[str]) -> bool:
    """私聊判定（§4.4）：房间在 `m.direct` 里 → 私聊；没记录时 joined 成员恰好 2 人。

    恰好 2 人 = 机器人 + 对方。不靠房间名猜。
    """
    if (getattr(room, "room_id", "") or "") in direct_rooms:
        return True
    return joined_count(room) == 2


def room_runtime(
    room: Any, *, account: str, bot_user_id: str, direct_rooms: set[str]
) -> RuntimeChat:
    """同步后的房间快照：聊天类型 + 自动名候选（私聊取对方名，群聊取房间名）。"""
    chat_type = (
        "private"
        if is_private(room, bot_user_id=bot_user_id, direct_rooms=direct_rooms)
        else "group"
    )
    count = joined_count(room)
    candidates = (
        private_name_candidates(room, bot_user_id=bot_user_id) if chat_type == "private" else []
    )
    candidates += room_name_candidates(room, count)
    return RuntimeChat(
        account=account,
        chat_id=getattr(room, "room_id", "") or "",
        chat_type=chat_type,
        candidates=list(dict.fromkeys(candidates)),
    )


def room_name_candidates(room: Any, member_count: int = 0) -> list[str]:
    """群聊名候选：m.room.name → canonical_alias → 成员名拼接 → room_id 本地部分。"""
    candidates: list[str] = []
    summary = getattr(room, "summary", None)
    name = getattr(room, "name", None) or (
        summary.get("m.room.name") if summary and hasattr(summary, "get") else None
    )
    if name:
        candidates.append(str(name))
    alias = getattr(room, "canonical_alias", None) or (
        summary.get("m.room.canonical_alias") if summary and hasattr(summary, "get") else None
    )
    if alias:
        candidates.append(str(alias))
    if member_count > 2:
        members = _member_names(room)
        if members:
            candidates.append(
                "+".join(members[:3]) + (f"等{member_count}人" if member_count > 3 else "")
            )
    room_id = getattr(room, "room_id", "") or ""
    if room_id:
        candidates.append(room_id.split(":", 1)[0].removeprefix("!"))
    return [c for c in candidates if c.strip()]


def private_name_candidates(room: Any, event: Any = None, *, bot_user_id: str = "") -> list[str]:
    """私聊名候选：对方 displayname → user_id 本地部分 → room_id 本地部分。"""
    candidates: list[str] = []
    other = _other_user(room, event, bot_user_id=bot_user_id)
    if other and other[0]:
        display = getattr(other[1], "display_name", None) or (
            other[1].get_display_name() if hasattr(other[1], "get_display_name") else None
        )
        if display:
            candidates.append(str(display))
        candidates.append(other[0].split(":", 1)[0].removeprefix("@"))
    room_id = getattr(room, "room_id", "") or ""
    if room_id:
        candidates.append(room_id.split(":", 1)[0].removeprefix("!"))
    return [c for c in candidates if c.strip()]


def _member_names(room: Any) -> list[str]:
    """房间成员可读名（最多取前几个拼接）。"""
    users = getattr(room, "users", None) or {}
    names: list[str] = []
    for user_id in list(users)[:5]:
        info = users[user_id]
        name = getattr(info, "display_name", None)
        if not name and hasattr(info, "get_display_name"):
            name = info.get_display_name()
        names.append(str(name or user_id.split(":", 1)[0].removeprefix("@")))
    return names


def _other_user(room: Any, event: Any, *, bot_user_id: str) -> tuple[str, Any] | None:
    """私聊里的「对方」：第一个不是机器人自己的成员，返回 (user_id, 成员信息)。"""
    own = bot_user_id or getattr(room, "own_user_id", "") or ""
    for user_id, info in (getattr(room, "users", None) or {}).items():
        if user_id != own:
            return user_id, info
    return None


__all__ = [
    "absorb_direct_rooms",
    "is_private",
    "joined_count",
    "private_name_candidates",
    "room_name_candidates",
    "room_runtime",
]
