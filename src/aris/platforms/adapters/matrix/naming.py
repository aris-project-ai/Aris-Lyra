"""房间 / 用户 → 原始候选名（§4.4 别名优先级链；平台无关拼接在 aliases.py）。"""

from __future__ import annotations

from typing import Any


def room_name_candidates(room: Any, member_count: int = 0) -> list[str]:
    """群聊名候选：m.room.name → canonical_alias → 成员名拼接 → room_id 本地部分。"""
    candidates: list[str] = []
    name = getattr(room, "name", None) or (
        room.summary.get("m.room.name") if hasattr(room, "summary") and room.summary else None
    )
    if name:
        candidates.append(str(name))
    alias = getattr(room, "canonical_alias", None) or (
        room.summary.get("m.room.canonical_alias")
        if hasattr(room, "summary") and room.summary
        else None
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


def private_name_candidates(room: Any, event: Any = None) -> list[str]:
    """私聊名候选：对方 displayname → user_id 本地部分 → room_id 本地部分。"""
    candidates: list[str] = []
    other = _other_user(room, event)
    if other:
        display = getattr(other, "display_name", None) or (
            other.get_display_name() if hasattr(other, "get_display_name") else None
        )
        if display:
            candidates.append(str(display))
        if other.user_id:
            candidates.append(other.user_id.split(":", 1)[0].removeprefix("@"))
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


def _other_user(room: Any, event: Any = None) -> Any:
    """私聊里的「对方」（非机器人成员）。"""
    users = getattr(room, "users", None) or {}
    for user_id, info in users.items():
        if user_id.startswith("@aris"):
            continue
        return info
    return None
