"""兜底主动检索与随机回忆(`MEMORY.md` §6.2)。

- **兜底检索**:距上次记忆检索超过 `retrieval.fallback_hours` 小时 → 用用户原问题
  检索一次,结果只注入、**不写库**(不算命中、不重置 `last_reinforced_at`、不计晋升)。
- **随机回忆**:轮末维护窗口内,满足间隔与空闲条件才跑,1~2 条加权随机,
  标注「你突然想起……」,同样不写库。
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from ...core import call, has_service
from ..conf import get_memory_config
from ..decay import effective_for_preset
from ..library.registry import open_library
from . import state

FALLBACK_LABEL = "[记忆·按需检索]"
RECALL_LABEL = "你突然想起……"
_FALLBACK_LIMIT = 5
_RECALL_POOL = 500
# 随机回忆的空闲条件:10 分钟内真人消息不超过这个数
_IDLE_WINDOW = timedelta(minutes=10)
_IDLE_MAX_MESSAGES = 5


def _library_for(cid: str) -> str | None:
    if not has_service("memory.library_for"):
        return None
    return call("memory.library_for", cid)


def _truncate(text: str, limit: int) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _human_count_since(cid: str, since: datetime, until: datetime) -> int:
    """经 `chat.history.read` 数 [since, until) 内的真人消息。"""
    if not has_service("chat.history.read"):
        return 0
    count = 0
    cursor: tuple[datetime, str, int] | None = None
    while True:
        page = (
            call(
                "chat.history.read",
                cid,
                since=since,
                until=until,
                after=cursor,
                include_content=False,
                limit=500,
            )
            or {}
        )
        for message in page.get("messages") or []:
            if str(message.get("speaker") or "") not in ("aris", "system"):
                count += 1
        cursor = page.get("next")
        if not cursor:
            return count


def fallback_context(cid: str, query: str) -> str:
    """兜底检索文本(空串 = 不注入)。只注入不写库。"""
    if not (query or "").strip():
        return ""
    cfg = get_memory_config()
    now = datetime.now(UTC)
    last = state.last_search(cid)
    if last is not None and now - last < timedelta(hours=cfg.retrieval.fallback_hours):
        return ""
    library_id = _library_for(cid)
    if not library_id:
        return ""
    from .retrieve import retrieve

    try:
        with call("store.connect") as conn, open_library(library_id, conn=conn) as backend:
            if backend is None:
                return ""
            items = retrieve(backend, cid, query, scope="refined", limit=_FALLBACK_LIMIT)
    except Exception as exc:  # noqa: BLE001 —— 兜底失败不阻断对话
        logger.warning(f"兜底记忆检索失败，跳过：{type(exc).__name__}: {exc}")
        return ""
    if not items:
        return ""
    # 兜底也算一次检索:否则每轮都会重复注入同一批
    state.mark_search(cid, now)
    lines = [FALLBACK_LABEL]
    lines += [
        f"- [{item.occurred_from:%Y-%m-%d %H:%M}] {_truncate(item.content, 120)}" for item in items
    ]
    return "\n".join(lines)


def _entry_eff(entry: Any, now: datetime) -> float:
    last = entry.last_reinforced_at or entry.occurred_from
    try:
        return effective_for_preset(
            entry.preset, now=now, last_reinforced_at=last, weight=entry.weight
        )
    except ValueError:
        return float(entry.weight)


def maybe_recall(cid: str) -> str | None:
    """随机回忆:满足全部条件才跑;返回待注入文本(否则 None)。

    条件(§6.2):轮末窗口、距上次回忆 ≥ 随机间隔、10 分钟内输入 ≤5 条。
    不写库、不计晋升;与两周记共用窗口时由调用方保证两周记优先。
    """
    cfg = get_memory_config()
    now = datetime.now(UTC)
    last = state.last_recall(cid)
    interval = timedelta(
        hours=random.uniform(
            cfg.retrieval.random_recall_hours_min, cfg.retrieval.random_recall_hours_max
        )
    )
    if last is not None and now - last < interval:
        return None
    if _human_count_since(cid, now - _IDLE_WINDOW, now) > _IDLE_MAX_MESSAGES:
        return None
    library_id = _library_for(cid)
    if not library_id:
        return None
    try:
        with call("store.connect") as conn, open_library(library_id, conn=conn) as backend:
            if backend is None:
                return None
            entries = backend.fetch_entries(
                cid, kinds=("event",), visibility=("normal",), limit=_RECALL_POOL
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"随机回忆失败，跳过：{type(exc).__name__}: {exc}")
        return None
    pool = [(entry, _entry_eff(entry, now)) for entry in entries]
    pool = [(entry, weight) for entry, weight in pool if weight >= 8]
    if not pool:
        return None
    size = random.randint(1, min(2, len(pool)))
    picked = random.choices([entry for entry, _ in pool], weights=[w for _, w in pool], k=size)
    seen: set[str] = set()
    unique = []
    for entry in picked:
        if entry.entry_id not in seen:
            seen.add(entry.entry_id)
            unique.append(entry)
    state.mark_recall(cid, now)
    text = (
        RECALL_LABEL
        + "\n"
        + "\n".join(
            f"- [{entry.occurred_from:%Y-%m-%d %H:%M}] {_truncate(entry.content, 120)}"
            for entry in unique
        )
    )
    state.set_pending_recall(cid, text)
    return text


__all__ = [
    "FALLBACK_LABEL",
    "RECALL_LABEL",
    "fallback_context",
    "maybe_recall",
]
