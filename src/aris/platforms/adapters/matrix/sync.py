"""`/sync` 循环：since 续传 / event_id 去重 / 离线回放窗口 / 有限翻页 / 房间快照。

本文件是同步语义的唯一实现点（§4.4）：
- `next_batch` 持久化到 state（断线重连带同一 since；**处理完本轮事件才落盘**，
  中途异常不会把没处理到的事件丢掉）；
- 首次同步（无 since）只建房间清单 / 成员 / 别名状态，**不回放历史**；
- 续传时只处理 `origin_server_ts` 落在 `offline_replay_minutes` 内的事件，
  每房间每轮最多 `offline_replay_max_per_room` 条（连接建立时清零计数）；
- timeline `limited: true` 继续翻页直到 False；
- `M_BAD_PAGINATION` → 丢弃 since 重新全量同步。

房间快照（聊天类型 + 自动名候选）在**处理事件之前**发给 manager：别名簿要先有这个房间，
入站段头与 `send_message` 的目标解析才拿得到名字。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from loguru import logger
from nio import AsyncClient, JoinError, SyncError

from ...aliases import RuntimeChat
from ...contract import Inbound
from .naming import absorb_direct_rooms, room_runtime


async def sync_forever(
    client: AsyncClient,
    account: Any,
    *,
    on_inbound: Callable[[Inbound], None],
    on_rooms: Callable[[list[RuntimeChat]], None],
    seen: set[str],
    load_since: Callable[[], str],
    save_since: Callable[[str], None],
    load_state: Callable[[], dict],
    save_state: Callable[[dict], None],
) -> None:
    """同步主循环（永不正常返回；异常按三分类上抛给 manager）。"""
    since = load_since()
    first_sync = not since
    # 私聊房间集合：上一轮运行落盘的接着用（带 since 续传不会再收到 m.direct 全量）
    direct_rooms: set[str] = set(load_state().get("direct_rooms") or [])
    replay_budget: dict[str, int] = {}
    while True:
        resp = await client.sync(timeout=30000, since=since or None)
        if isinstance(resp, SyncError):
            _raise_classified(resp, account)
        since = resp.next_batch  # 先只记在内存里，处理完本轮事件再落盘（见循环末尾）

        joined = getattr(resp.rooms, "join", None) or {}
        invited = getattr(resp.rooms, "invite", None) or {}
        if account.auto_join:
            for room_id in invited:
                await _join_quietly(client, room_id, account)

        # m.direct：首同步带全量，之后只有增量；有变化就落盘
        direct_changed = absorb_direct_rooms(
            getattr(resp, "account_data_events", None), direct_rooms
        )
        if direct_changed:
            save_state({"direct_rooms": sorted(direct_rooms)})
        if first_sync or direct_changed or joined or invited:
            try:
                on_rooms(_snapshot(client, account, direct_rooms))
            except Exception:  # noqa: BLE001 —— 别名簿是附属功能，坏了不能挡消息
                logger.exception(f"[{account.id}] 房间快照处理失败（本轮别名簿不更新）")

        if first_sync:
            # 首同步只建房间清单 / 成员 / 别名状态，不回放历史（§4.4）
            first_sync = False
            replay_budget.clear()
            save_since(since)
            continue

        for room_id, info in joined.items():
            budget = replay_budget.setdefault(room_id, account.offline_replay_max_per_room)
            room = client.rooms.get(room_id)
            for event in info.timeline.events:
                if event.event_id in seen:
                    continue
                seen.add(event.event_id)
                # 跨进程 / 重连判重：数据库记录（§4.4 平台层去重，不做 LRU）
                from ...dedup import claim

                if not claim(account.id, event.event_id, room_id):
                    continue
                if _too_old(event, account.offline_replay_minutes) or budget <= 0:
                    continue  # 超出回放窗口：只记日志（manager 层），不进上下文
                image_path = await _download_image(client, event, account)
                inbound = _to_inbound_safe(
                    client, room, event, account, direct_rooms=direct_rooms, image_path=image_path
                )
                if inbound is not None:
                    on_inbound(inbound)
                budget -= 1
        replay_budget.clear()  # 连接建立时清零（每轮 sync = 一次成功连接）
        # 事件处理完才落盘 since：中途异常重连时会从旧的 since 重取这一轮，
        # 已处理过的由 seen / claim 挡住，没处理到的不会丢
        save_since(since)


def _snapshot(client: Any, account: Any, direct_rooms: set[str]) -> list[RuntimeChat]:
    """当前已加入房间的运行时快照（`client.rooms` 只含已加入的，被邀请未加入的不算）。"""
    return [
        room_runtime(
            room, account=account.id, bot_user_id=account.user_id, direct_rooms=direct_rooms
        )
        for room in client.rooms.values()
    ]


async def _join_quietly(client: Any, room_id: str, account: Any) -> None:
    """自动进房（账号级 `auto_join`）：收到邀请即接受；失败只记日志，不影响同步循环。"""
    try:
        resp = await client.join(room_id)
    except Exception as exc:  # noqa: BLE001 —— 单个房间进不去不该拖垮同步
        logger.warning(f"[{account.id}] 自动进房异常 {room_id}：{exc}")
        return
    if isinstance(resp, JoinError):
        errcode = getattr(resp, "errcode", "")
        logger.warning(f"[{account.id}] 自动进房失败 {room_id}：{resp.status_code}/{errcode}")
        return
    logger.info(f"[{account.id}] 已接受邀请进房 {room_id}")


def _too_old(event: Any, replay_minutes: int) -> bool:
    """事件时间超出回放窗口（origin_server_ts 是 UTC 毫秒）。"""
    if replay_minutes <= 0:
        return True
    age_s = time.time() - event.server_timestamp / 1000
    return age_s > replay_minutes * 60


def _to_inbound_safe(
    client: Any,
    room: Any,
    event: Any,
    account: Any,
    *,
    direct_rooms: set[str],
    image_path: str | None = None,
) -> Inbound | None:
    """事件转换封装（events.to_inbound；解析失败只记日志）。

    聊天类型与显示名按房间现算：事件处理晚于房间快照，但房间对象在同一轮里可能又变了。
    """
    from . import events
    from .naming import room_runtime

    if room is None:
        return None
    try:
        snapshot = room_runtime(
            room, account=account.id, bot_user_id=account.user_id, direct_rooms=direct_rooms
        )
        return events.to_inbound(
            room,
            event,
            account=account.id,
            bot_user_id=account.user_id,
            chat_type=snapshot.chat_type,
            display_name=snapshot.candidates[0] if snapshot.candidates else "",
            image_path=image_path,
        )
    except Exception as exc:  # noqa: BLE001 —— 单事件解析失败不炸同步循环
        logger.warning(f"[{account.id}] 事件解析失败：{exc}")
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
        logger.info(
            f"[{account.id}] 图片超限（{declared} > {limit} 字节），不下载 {event.event_id}"
        )
        return None  # 明文声明即超限：不下载
    from ...state import account_dir
    from .media import download_image

    dest = account_dir(account.id) / "media" / (event.event_id.replace("$", "") + ".bin")
    try:
        path = await download_image(client, url, dest, limit)
    except Exception as exc:  # noqa: BLE001 —— 单图下载失败不影响消息流
        logger.warning(f"[{account.id}] 图片下载失败 {event.event_id}：{exc}")
        return None
    if path is None:
        logger.info(f"[{account.id}] 图片实际大小超限，未落盘 {event.event_id}")
    return str(path) if path is not None else None
