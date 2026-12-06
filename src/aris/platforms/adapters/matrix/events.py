"""nio 事件 → contract.Inbound（全仓唯一 import nio 事件的地方）。"""

from __future__ import annotations

import datetime

from nio import (
    Event,
    MatrixRoom,
    RoomMessageText,
    UnknownBadEvent,
)

from ...contract import ChatRef, Inbound


def to_inbound(
    room: MatrixRoom,
    event: Event,
    *,
    account: str,
    bot_user_id: str,
    chat_type: str,
    image_path: str | None = None,
    allow_image: bool = True,
) -> Inbound | None:
    """把一条 timeline 事件转成 Inbound；不认识的事件返回 None（跳过）。"""
    if isinstance(event, UnknownBadEvent):
        return None
    if not isinstance(event, RoomMessageText):
        return None  # v1 只处理文本；图片经 media 下载后由 caller 附 image_path 再转
    occurred = datetime.datetime.fromtimestamp(
        event.server_timestamp / 1000,
        tz=datetime.UTC,
    )
    is_mention = _mentions_bot(event, bot_user_id)
    return Inbound(
        account=account,
        chat=ChatRef(
            account=account,
            chat_id=room.room_id,
            chat_type=chat_type,
            display_name="",  # naming 层回填
        ),
        sender=event.sender,
        sender_name=_sender_name(room, event.sender),
        text=event.body,
        event_id=event.event_id,
        occurred_at=occurred,
        image_path=image_path if allow_image else None,
        is_mention=is_mention,
        is_reply_to_bot=_is_reply_to(room, event, bot_user_id),
        raw={
            "event_id": event.event_id,
            "sender": event.sender,
            "origin_server_ts": event.server_timestamp,
        },
    )


def _mentions_bot(event: RoomMessageText, bot_user_id: str) -> bool:
    """m.mentions.user_ids 是否含机器人（Matrix 1.7+）。"""
    source = getattr(event, "source", {}) or {}
    content = source.get("content", {}) if isinstance(source, dict) else {}
    mentions = (content.get("m.mentions") or {}).get("user_ids", [])
    return bot_user_id in mentions


def _is_reply_to(room: MatrixRoom, event: RoomMessageText, bot_user_id: str) -> bool:
    """m.in_reply_to 指向机器人消息。"""
    source = getattr(event, "source", {}) or {}
    content = source.get("content", {}) if isinstance(source, dict) else {}
    rel = (content.get("m.relates_to") or {}).get("m.in_reply_to", {})
    replied = str(rel.get("event_id", ""))
    if not replied:
        return False
    return replied in {getattr(m, "event_id", "") for m in room.messages.values()}


def _sender_name(room: MatrixRoom, sender: str) -> str:
    """发送者可读名（displayname 回退 user_id 本地部分）。"""
    info = (getattr(room, "users", None) or {}).get(sender)
    name = getattr(info, "display_name", None) if info else None
    return str(name or sender.split(":", 1)[0].removeprefix("@"))


__all__ = ["to_inbound"]
