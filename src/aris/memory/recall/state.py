"""记忆的节流与待注入状态(进程内)。

- **上次检索时刻**:兜底主动检索按它判间隔(`MEMORY.md` §6.2)。真实
  `memory_search` 与兜底检索都会更新它;重启即清零(多一次兜底检索无害,
  不值得为它写库)。
- **上次随机回忆**:随机回忆间隔在 `retrieval.random_recall_hours_min/max` 之间随机。
- **待注入回忆**:随机回忆在轮末产生,下一轮请求开头拼进去,取一次即清。
"""

from __future__ import annotations

from datetime import UTC, datetime

_last_search: dict[str, datetime] = {}
_last_recall: dict[str, datetime] = {}
_pending_recall: dict[str, str] = {}


def mark_search(cid: str, when: datetime | None = None) -> None:
    _last_search[cid] = when or datetime.now(UTC)


def last_search(cid: str) -> datetime | None:
    return _last_search.get(cid)


def mark_recall(cid: str, when: datetime | None = None) -> None:
    _last_recall[cid] = when or datetime.now(UTC)


def last_recall(cid: str) -> datetime | None:
    return _last_recall.get(cid)


def set_pending_recall(cid: str, text: str) -> None:
    _pending_recall[cid] = text


def take_pending_recall(cid: str) -> str:
    """取出并清掉待注入的回忆(只注入一次)。"""
    return _pending_recall.pop(cid, "")


def reset() -> None:
    """清空全部状态(测试与切配置档用)。"""
    _last_search.clear()
    _last_recall.clear()
    _pending_recall.clear()


__all__ = [
    "last_recall",
    "last_search",
    "mark_recall",
    "mark_search",
    "reset",
    "set_pending_recall",
    "take_pending_recall",
]
