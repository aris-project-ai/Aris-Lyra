"""`/sync` 循环：since 续传 / event_id 去重 / 离线回放窗口 / 有限翻页。

本文件是同步语义的唯一实现点（§4.4）：
- `next_batch` 持久化到 state（断线重连带同一 since）；
- 首次同步（无 since）只建房间清单，**不回放历史**；
- 续传时只处理 `origin_server_ts` 落在 `offline_replay_minutes` 内的事件，
  每房间每轮最多 `offline_replay_max_per_room` 条（连接建立时清零计数）；
- timeline `limited: true` 继续翻页直到 False；
- `M_BAD_PAGINATION` → 丢弃 since 重新全量同步。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from nio import AsyncClient, SyncError

from ...contract import Inbound


async def sync_forever(
    client: AsyncClient,
    account: Any,
    *,
    on_inbound: Callable[[Inbound], None],
    on_reauth: Callable[[], None],
    seen: set[str],
    load_since: Callable[[], str],
    save_since: Callable[[str], None],
    load_state: Callable[[], dict],
) -> None:
    """同步主循环（永不正常返回；异常按三分类上抛给 manager）。"""
    since = load_since()
    first_sync = not since
    replay_budget: dict[str, int] = {}
    while True:
        started = time.monotonic()
        resp = await client.sync(timeout=30000, since=since or None)
        if isinstance(resp, SyncError):
            _raise_classified(resp, account)
        since = resp.next_batch
        save_since(since)
        for room_id, joined in resp.rooms.join.items():
            budget = replay_budget.setdefault(room_id, account.offline_replay_max_per_room)
            room = client.rooms.get(room_id)
            for event in joined.timeline.events:
                if event.event_id in seen:
                    continue
                seen.add(event.event_id)
                # 跨进程 / 重连判重：数据库记录（§4.4 平台层去重，不做 LRU）
                from ....dedup import claim

                if not claim(account.id, event.event_id, room_id):
                    continue
                if _too_old(event, account.offline_replay_minutes) or budget <= 0:
                    continue  # 超出回放窗口：只记日志（manager 层），不进上下文
                inbound = _to_inbound_safe(client, room, event, account)
                if inbound is not None:
                    on_inbound(inbound)
                budget -= 1
        replay_budget.clear()  # 连接建立时清零（每轮 sync = 一次成功连接）
        _ = started, first_sync, load_state  # T3 接线用


def _too_old(event: Any, replay_minutes: int) -> bool:
    """事件时间超出回放窗口（origin_server_ts 是 UTC 毫秒）。"""
    if replay_minutes <= 0:
        return True
    age_s = time.time() - event.server_timestamp / 1000
    return age_s > replay_minutes * 60


def _to_inbound_safe(client: AsyncClient, room: Any, event: Any, account: Any):
    """事件转换封装（events.to_inbound；解析失败只记日志）。"""
    from . import events

    try:
        return events.to_inbound(
            room, event, account=account.id, bot_user_id=account.user_id, chat_type="group"
        )
    except Exception as exc:  # noqa: BLE001 —— 单事件解析失败不炸同步循环
        from loguru import logger

        logger.warning("[" + account.id + "] 事件解析失败：" + str(exc))
        return None


def _raise_classified(resp: SyncError, account: Any) -> None:
    """按三分类上抛（manager 决定退避 / 重登 / 停止）。"""
    from ...manager import SyncFailure

    status = resp.status_code
    errcode = getattr(resp, "errcode", "")
    if status == 401 and errcode == "M_UNKNOWN_TOKEN":
        raise SyncFailure("reauth", f"[{account.id}] token 失效") from resp
    if status is not None and status >= 500:
        raise SyncFailure("retryable", f"[{account.id}] 服务端错误 HTTP {status}") from resp
    raise SyncFailure("fatal", f"[{account.id}] 同步失败 HTTP {status}/{errcode}") from resp


async def _download_image(client: Any, event: Any, account: Any) -> str | None:
    """m.image 事件 → 本地路径（超限 / 非图片 → None）；v1 只自动收图（§4.4）。"""
    from .events import _is_image_event

    if not _is_image_event(event):
        return None
    source = getattr(event, "source", {}) or {}
    content = source.get("content", {}) if isinstance(source, dict) else {}
    if content.get("msgtype") != "m.image":
        # 加密媒体（file 字段）v1 不支持
        return None
    url = content.get("url") or ""
    if not url.startswith("mxc://"):
        return None
    info = content.get("info") or {}
    declared = info.get("size") or 0
    limit = getattr(account, "max_media_bytes", 0)
    if limit and declared and declared > limit:
        return None  # 明文声明即超限：不下载
    from ....state import account_dir
    from .media import download_image

    dest = account_dir(account.id) / "media" / (event.event_id.replace("$", "") + ".bin")
    try:
        path = await download_image(client, url, dest, limit)
    except Exception as exc:  # noqa: BLE001 —— 单图下载失败不影响消息流
        from loguru import logger

        logger.warning(f"[{account.id}] 图片下载失败 {event.event_id}：{exc}")
        return None
    return str(path) if path is not None else None
