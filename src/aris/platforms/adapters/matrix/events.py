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
        # v1 只自动下载图片（m.image）；视频 / 音频 / 文件只给占位（§4.4）
        image_path = _maybe_image(event, account=account, allow_image=allow_image)
        if image_path is not None or _is_image_event(event):
            return Inbound(
                account=account,
                chat=ChatRef(
                    account=account, chat_id=room.room_id, chat_type=chat_type, display_name=""
                ),
                sender=event.sender,
                sender_name=_sender_name(room, event.sender),
                text="[图片]" if image_path else "[图片未下载]",
                event_id=event.event_id,
                occurred_at=datetime.datetime.fromtimestamp(
                    event.server_timestamp / 1000, tz=datetime.UTC
                ),
                image_path=image_path,
                raw={"event_id": event.event_id, "sender": event.sender},
            )
        return None  # 其余事件类型（表情 / 编辑 / 回执等）跳过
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


def _is_image_event(event: Event) -> bool:
    """是否 m.image（RoomMessageImage 或 source msgtype 判定）。"""
    from nio import RoomMessageImage

    if isinstance(event, RoomMessageImage):
        return True
    source = getattr(event, "source", {}) or {}
    content = source.get("content", {}) if isinstance(source, dict) else {}
    return content.get("msgtype") == "m.image"


def _maybe_image(event: Event, *, account: str, allow_image: bool = True) -> str | None:
    """图片事件 → 本地路径（v1 同步下载；超限 / 关闭时 None）。

    下载本体在 media.py（async）——sync 循环里调用方是 async 的，这里只做
    同步判空，实际下载由 sync.py 的 `_download_if_image` 完成后回填。
    """
    return None  # 由 sync.py 下载后回填（保持 events 纯同步 / 可测）
