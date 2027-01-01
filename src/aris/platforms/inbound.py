"""入站接线（T5）：platforms Inbound → chat.submit（含白名单 / 门控 / # 命令拦截）。

分工（§4.4）：平台层管协议、白名单、门控；chat 层管会话执行（队列 / 攒批 / 轮次 / 段头）。
段头由 chat 层组装（S6 已实现）；平台层只提供 chat_label / sender_label。
"""

from __future__ import annotations

from typing import Any

from aris.service.chat import submit as bus_chat_submit

from .aliases import AliasBook, whitelist_allows
from .config import PlatformAccount, PlatformsConfig, platform_label
from .contract import Inbound as PlatformInbound
from .gating import classify, evaluate, is_slash_command, resolve_gate


def deliver(
    *,
    inbound: PlatformInbound,
    account: PlatformAccount,
    config: PlatformsConfig,
    book: AliasBook,
) -> dict:
    """一条入站消息的完整准入口：白名单 → 门控 → # 拦截 → chat.submit。"""
    # 1) 白名单（§4.4：私聊看 user_id，群聊看 room_id；enabled=False 不限）
    if not whitelist_allows(
        whitelist=account.whitelist,
        chat_id=inbound.chat.chat_id,
        sender=inbound.sender,
    ):
        return {"accepted": False, "reason": "whitelist"}

    # 2) 门控（[[chats]] 覆盖 → gate_defaults.<type>）
    override = next(
        (ch for ch in config.chats if ch.id == inbound.chat.chat_id and ch.account == account.id),
        None,
    )
    # `[[chats]].type` 可手工覆盖同步判出的聊天类型（§4.4 私聊判定）
    chat_type = override.type if override is not None else inbound.chat.chat_type
    gate, probability = resolve_gate(
        chat_type=chat_type,
        gate_override=override.gate if override else None,
        defaults=account.gate_defaults,
    )
    trigger = classify(
        chat_type=chat_type,
        is_mention=inbound.is_mention,
        is_reply_to_bot=inbound.is_reply_to_bot,
        is_slash=inbound.text.strip().startswith("/#"),
    )
    verdict = evaluate(
        gate=gate,
        trigger=trigger,
        is_reply_to_bot=inbound.is_reply_to_bot,
        probability=probability,
    )
    if gate not in ("decision_batch", "probability") and not verdict.allowed:
        return {"accepted": False, "reason": "gated", "gate": gate}

    # 3) /# 命令拦截（§4.4：命中控制项走控制项入口；未命中剥前缀当普通消息）
    is_cmd, cmd_name, cmd_arg = is_slash_command(inbound.text)
    text_for_model = inbound.text
    if is_cmd:
        # 平台 /# 入口（平台自己的帮助与指令表，通用动作委托 chat.submit）
        from .commands import dispatch_platform_command

        reply_text = dispatch_platform_command(account.cid, cmd_name, cmd_arg)
        if reply_text is not None:
            return {"accepted": True, "reason": "control", "reply": reply_text, "trigger": "slash"}
        # 未命中指令表的 /#XXX = 「指定对模型说话」——剥前缀按普通消息
        text_for_model = inbound.text[2:].strip()

    # 4) chat.submit
    from aris.core.inbound import InboundMessage

    entry = book.resolve(_alias_of(book, inbound))
    if entry is None:
        # 首条入站可能早于房间快照：就地登记，保证 chat_label 与 send_message 的 target 一致
        book.register(
            account=inbound.account,
            account_display=getattr(account, "name", "") or account.id,
            chat_id=inbound.chat.chat_id,
            chat_type=chat_type,
            manual_name=override.name if override is not None else "",
            auto_candidates=[inbound.chat.display_name],
        )
        entry = book.resolve(_alias_of(book, inbound))
    chat_label = entry.alias if entry else (inbound.chat.display_name or inbound.chat.chat_id)
    message = InboundMessage(
        cid=account.cid,
        platform=platform_label(account),
        account_id=inbound.account,
        chat_id=inbound.chat.chat_id,
        chat_type=chat_type,
        chat_label=chat_label,
        sender_id=inbound.sender,
        sender_label=inbound.sender_name,
        event_id=inbound.event_id,
        text=text_for_model,
        occurred_at=_to_local_naive(inbound.occurred_at),
        trigger=verdict.trigger,
    )
    if gate in ("decision_batch", "probability"):
        from .decision import get_batcher

        batcher = get_batcher()
        chat_key = message.source_key("per_chat")
        batcher.feed(message, chat_key=chat_key)
        if gate == "decision_batch" and not verdict.allowed:
            batcher.enqueue(
                message,
                chat_key=chat_key,
                probability=probability,
                chat_label=chat_label,
            )
            return {"accepted": True, "reason": "decision_pending", "trigger": "probability"}
        if verdict.trigger == "probability" or gate == "decision_batch":
            # 概率 / 决策判「说」或触发命中：缓冲旧消息一次性冲刷落库，再提交本批（§8.9）
            batcher.flush_and_submit(account.cid, chat_key, [message])
            return {"accepted": True, "reason": "delivered", "trigger": verdict.trigger}

    result = bus_chat_submit(message)
    accepted = bool(result and getattr(result, "accepted", False))
    return {
        "accepted": accepted,
        "reason": getattr(result, "reason", ""),
        "trigger": verdict.trigger,
    }


def _alias_of(book: AliasBook, inbound: Any) -> str:
    """按 chat_id 找已注册别名（解析失败给空串走 display_name 回退）。"""
    for alias, entry in book.entries.items():
        if entry.chat_id == inbound.chat.chat_id and entry.account == inbound.account:
            return alias
    return ""


def _to_local_naive(occurred: Any) -> Any:
    """UTC aware → 本地 naive（PG timestamptz 历史口径用 naive 本地，S6 约定）。"""
    import datetime

    if occurred is None:
        return datetime.datetime.now()
    if isinstance(occurred, datetime.datetime):
        return occurred.astimezone().replace(tzinfo=None)
    return occurred
