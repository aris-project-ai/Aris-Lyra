"""对话历史页（S10 T18）：小会话 / 大会话两视图，只读。

契约见 `MEMORY.md` §15 与 `S10` §9 §4.26：

- 左 1/3 列表、右 2/3 详情；右侧上 = 消息，下 = 事件与笔记（仅大会话视图有下半）；
- 小会话：`chat_sessions` 按最后活跃倒序（每页 30），消息按 seq 正序（每页 50，DOM 留 300）；
- 大会话：`memory_conversations` 按需重算，消息跨小会话按时间正序，段内事件与笔记只读；
- 手机端不左右分，改成从上到下竖排。

本页不触发 LLM，也不改任何数据。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from loguru import logger

from aris.core.bus.character import list as bus_character_list
from aris.core.bus.chat.history import recent as bus_chat_history_recent
from aris.core.bus.chat.history import session as bus_chat_history_session
from aris.core.bus.chat.sessions import list as bus_chat_sessions_list
from aris.core.bus.memory.entries import list as bus_memory_entries_list
from aris.core.bus.memory.notes import list as bus_memory_notes_list
from aris.core.bus.memory.timeline import conversations as bus_memory_timeline_conversations

from ..templates import render

router = APIRouter()

SESSION_PAGE = 30
MESSAGE_PAGE = 50
DOM_LIMIT = 300


def _characters() -> list[dict]:
    if not bus_character_list.bound:
        return []
    try:
        return bus_character_list() or []
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"历史页读取角色列表失败：{exc}")
        return []


def _pick(roles: list[dict], cid: str) -> dict | None:
    if not roles:
        return None
    if cid:
        for role in roles:
            if role.get("cid") == cid:
                return role
    return roles[0]


def _parse_time(text: str) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _cursor(text: str) -> tuple | None:
    """`ISO|session_id|seq` → 排序键；坏输入当没有。"""
    parts = text.split("|")
    if len(parts) != 3:
        return None
    moment = _parse_time(parts[0])
    if moment is None:
        return None
    try:
        return (moment, parts[1], int(parts[2]))
    except ValueError:
        return None


def _cursor_text(cursor: tuple | None) -> str:
    if cursor is None:
        return ""
    moment, session, seq = cursor
    return f"{moment.isoformat()}|{session}|{seq}"


def _safe(contract: Any, *args: Any, default: Any = None, **kwargs: Any) -> Any:
    if not contract.bound:
        return default
    try:
        return contract(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"{contract.path} 失败：{type(exc).__name__}: {exc}")
        return default


@router.get("/history", response_class=HTMLResponse)
def history_page(
    request: Request,
    character: str = "",
    view: str = "small",
    session: str = "",
    conversation: str = "",
    before_seq: int = 0,
    before_time: str = "",
    before_session: str = "",
) -> HTMLResponse:
    """历史页：两视图共用左栏；右侧按视图取数。"""
    roles = _characters()
    role = _pick(roles, character)
    cid = role["cid"] if role else ""
    view = "large" if view == "large" else "small"
    context: dict = {
        "characters": roles,
        "character": role,
        "cid": cid,
        "view": view,
        "dom_limit": DOM_LIMIT,
        "error": "",
    }
    if not roles or not cid:
        return render(request, "history.html", context, active_page="history")

    if view == "small":
        before = _parse_time(before_session)
        page = _safe(bus_chat_sessions_list, cid, limit=SESSION_PAGE, before=before, default=None)
        if page is None:
            context["error"] = "无法读取会话列表（数据库未运行或 chat 未装配）"
            return render(request, "history.html", context, active_page="history")
        sessions = page["sessions"]
        chosen = session or (sessions[0]["session_id"] if sessions else "")
        messages: list[dict] = []
        next_seq = None
        if chosen and bus_chat_history_session.bound:
            payload = _safe(
                bus_chat_history_session,
                cid,
                chosen,
                before_seq=before_seq or None,
                limit=MESSAGE_PAGE,
                include_tools=True,
                default=None,
            )
            if payload:
                messages = payload["messages"]
                next_seq = payload["next"]
        context.update(
            {
                "sessions": sessions,
                "session": chosen,
                "messages": messages,
                "next_seq": next_seq,
                "next_session": page["next"],
                "before_session": before_session,
                "covered_upto": max(
                    (m["covers_upto_seq"] for m in messages if m.get("covers_upto_seq")),
                    default=None,
                ),
            }
        )
        return render(request, "history.html", context, active_page="history")

    # ---- 大会话视图
    conversations = _safe(bus_memory_timeline_conversations, cid, default=[]) or []
    chosen_conv = next(
        (item for item in conversations if item["conversation_id"] == conversation),
        conversations[0] if conversations else None,
    )
    context.update(
        {
            "conversations": conversations,
            "conversation": chosen_conv,
            "events": [],
            "notes": [],
            "messages": [],
            "next_time": "",
        }
    )
    if chosen_conv is None:
        return render(request, "history.html", context, active_page="history")
    start = _parse_time(chosen_conv["started_at"])
    end = _parse_time(chosen_conv["ended_at"])
    before_cursor = _cursor(before_time)
    payload = _safe(
        bus_chat_history_recent,
        cid,
        since=start,
        until=end,
        before=before_cursor,
        limit=MESSAGE_PAGE,
        include_tools=True,
        default=None,
    )
    if payload:
        context["messages"] = payload["messages"]
        context["next_time"] = _cursor_text(payload["next"])
    context["covered_upto"] = max(
        (msg["covers_upto_seq"] for msg in context["messages"] if msg.get("covers_upto_seq")),
        default=None,
    )

    library = (role or {}).get("library_id") or ""
    if library:
        context["events"] = (
            _safe(
                bus_memory_entries_list,
                library,
                cid,
                kind="event",
                since=start,
                until=end,
                limit=200,
                default=[],
            )
            or []
        )
        all_notes = _safe(bus_memory_notes_list, cid, default=[]) or []
        context["notes"] = [note for note in all_notes if _in_range(note, start, end)]
    return render(request, "history.html", context, active_page="history")


def _in_range(note: dict, start: datetime | None, end: datetime | None) -> bool:
    """笔记的 created_at 是否落在段内（ISO8601 字符串 → datetime 再比）。"""
    moment = _parse_time(str(note.get("created_at") or ""))
    if moment is None:
        return False
    if start is not None and moment < start:
        return False
    return end is None or moment <= end


__all__ = ["router"]
