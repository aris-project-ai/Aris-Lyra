"""发送：txnId 幂等 / 回复（m.relates_to）/ @（m.mentions + 正文可读名）。"""

from __future__ import annotations

import uuid
from typing import Any

from nio import AsyncClient, RoomSendResponse

from ...contract import Outbound, SendResult


async def send_message(client: AsyncClient, outbound: Outbound) -> SendResult:
    """发一条 m.text（回复 / mention 按契约拼 content；txnId 幂等）。"""
    content: dict[str, Any] = {"msgtype": "m.text", "body": outbound.text}
    if outbound.reply_to_event_id:
        content["m.relates_to"] = {"m.in_reply_to": {"event_id": outbound.reply_to_event_id}}
        # 老客户端只认正文 fallback：> 引用原消息首行
        content["body"] = f"> * <{outbound.reply_to_event_id}>\n{outbound.text}"
    if outbound.mention_user_ids:
        content["m.mentions"] = {"user_ids": list(outbound.mention_user_ids)}
    txn = outbound.txn_id or uuid.uuid4().hex
    resp = await client.room_send(
        outbound.chat_id, "m.room.message", content, tx_id=txn, ignore_unverified_devices=True
    )
    if isinstance(resp, RoomSendResponse):
        return SendResult(ok=True, event_id=resp.event_id)
    unknown = getattr(resp, "status_code", 0) == 0  # nio 网络层超时 status=0
    return SendResult(
        ok=False,
        error=(f"HTTP {getattr(resp, 'status_code', '?')}/{getattr(resp, 'errcode', '?')}"),
        unknown=unknown,
    )
