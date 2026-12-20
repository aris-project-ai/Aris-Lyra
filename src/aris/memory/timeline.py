"""大会话:按消息时间戳做 1D 最大间隔切分(`MEMORY.md` §9.0)。

- **大会话 = 一段连续时间**,与「小会话」(一次 LLM 调用的上下文窗口)正交:
  换会话、压缩都不影响它;用途是判断哪段时间在做事、哪段时间空着。
- **数据点** = `chat_messages` 里 `kind = user | assistant` 的 `occurred_at`
  (`system` / `compact` 是派生行,不制造虚假活跃点)。
- **切分**:对每个候选切点算
  `d² = m(n-m)/n · (x̄₂ - x̄₁)²`,取最大处切;1D 下这等价于最大间隔处。
  递归切到**段内最大间隔 < 2 小时**为止。
- **物化 + 代际标记**:结果写 `memory_conversations`;`covers_upto_id` 记这次覆盖到的
  最新消息 ref(`<session_id>:<seq>`)。ref 没变就不重算(幂等,不引定时器)。
- **同步重算**:10 万点以内是毫秒级(S10 §7.2 实测),不做异步状态机。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from loguru import logger

from ..core import call, has_service
from .backends.base import ConversationRow, MemoryBackend
from .library.registry import open_library

# 递归停止条件:段内最大间隔小于它
MAX_GAP = timedelta(hours=2)
# 一页读多少条历史信封
_PAGE = 1000


@dataclass(frozen=True)
class Segment:
    """一段大会话。"""

    started_at: datetime
    ended_at: datetime
    count: int


def split_score(values: Sequence[float], m: int) -> float:
    """切在第 m 个点之后的 k-means 二分得分(越大越该切)。"""
    n = len(values)
    if not 0 < m < n:
        return 0.0
    left, right = values[:m], values[m:]
    mean_left = sum(left) / len(left)
    mean_right = sum(right) / len(right)
    return (len(left) * len(right) / n) * (mean_right - mean_left) ** 2


def _best_split(values: Sequence[float]) -> int:
    """最大得分处的切点(前缀和逐步推进,O(n);相同分数取更小的 m)。"""
    n = len(values)
    total = sum(values)
    prefix = 0.0
    best_m = 1
    best = -1.0
    for m in range(1, n):
        prefix += values[m - 1]
        mean_left = prefix / m
        mean_right = (total - prefix) / (n - m)
        score = (m * (n - m) / n) * (mean_right - mean_left) ** 2
        if score > best:
            best = score
            best_m = m
    return best_m


def cluster_points(points: Sequence[datetime], *, max_gap: timedelta = MAX_GAP) -> list[Segment]:
    """1D 最大间隔切分:递归切到段内最大间隔 < `max_gap`;返回按时间升序的段。"""
    ordered = sorted(points)
    if not ordered:
        return []
    base = ordered[0]
    seconds = [(point - base).total_seconds() for point in ordered]
    limit = max_gap.total_seconds()
    pending: list[tuple[int, int]] = [(0, len(ordered))]
    result: list[Segment] = []
    while pending:
        lo, hi = pending.pop()
        values = seconds[lo:hi]
        n = len(values)
        largest = max((values[i] - values[i - 1] for i in range(1, n)), default=0.0)
        if n == 1 or largest < limit:
            result.append(Segment(ordered[lo], ordered[hi - 1], n))
            continue
        cut = lo + _best_split(values)
        pending.append((lo, cut))
        pending.append((cut, hi))
    result.sort(key=lambda segment: segment.started_at)
    return result


# ------------------------------------------------------------------ 数据与重算


def _library_for(cid: str) -> str | None:
    if not has_service("memory.library_for"):
        return None
    return call("memory.library_for", cid)


def _read_points(cid: str) -> list[tuple[datetime, str]]:
    """经 `chat.history.read` 分页取 (occurred_at, ref);只要信封,不取正文。"""
    if not has_service("chat.history.read"):
        return []
    points: list[tuple[datetime, str]] = []
    cursor: tuple[datetime, str, int] | None = None
    while True:
        page = (
            call("chat.history.read", cid, include_content=False, after=cursor, limit=_PAGE) or {}
        )
        for message in page.get("messages") or []:
            moment = message.get("occurred_at")
            if moment is not None and message.get("kind") in ("user", "assistant"):
                points.append((moment, str(message.get("ref") or "")))
        cursor = page.get("next")
        if not cursor:
            return points


def _latest_ref(cid: str) -> str | None:
    if not has_service("chat.history.latest"):
        return None
    return call("chat.history.latest", cid)


def _commit(backend: MemoryBackend, conn: Any) -> None:
    if backend.backend == "lite":
        backend._conn.commit()
    else:
        conn.commit()


def _conversation_id(cid: str, segment: Segment) -> str:
    """段 id 由边界确定性生成:重算后同一段的 id 不变(幂等的身份口径)。"""
    identity = (
        f"aris:conversation:{cid}:{segment.started_at.isoformat()}:{segment.ended_at.isoformat()}"
    )
    return str(uuid5(NAMESPACE_URL, identity))


def recompute(
    backend: MemoryBackend,
    cid: str,
    *,
    points: list[tuple[datetime, str]] | None = None,
    latest_ref: str | None = None,
) -> int:
    """全量重算并替换该 cid 的大会话分段,返回段数。

    `covers_upto_id` 每行都记同一个代际标记(任取一行都能判断是否需要重算)。
    """
    pairs = _read_points(cid) if points is None else points
    marker = latest_ref if latest_ref is not None else (pairs[-1][1] if pairs else None)
    segments = cluster_points([moment for moment, _ in pairs])
    computed_at = datetime.now(UTC)
    rows = [
        ConversationRow(
            conversation_id=_conversation_id(cid, segment),
            cid=cid,
            started_at=segment.started_at,
            ended_at=segment.ended_at,
            message_count=segment.count,
            computed_at=computed_at,
            covers_upto_id=marker,
        )
        for segment in segments
    ]
    backend.replace_conversations(cid, rows, computed_at=computed_at)
    logger.debug(f"大会话重算完成(cid={cid}):{len(rows)} 段,覆盖到 {marker}")
    return len(rows)


def ensure_fresh(backend: MemoryBackend, cid: str) -> list[ConversationRow]:
    """代际标记没过期就直接返回;有新消息就同步重算。"""
    latest = _latest_ref(cid)
    existing = backend.list_conversations(cid, limit=1)
    if latest is not None and existing and existing[0].covers_upto_id == latest:
        return backend.list_conversations(cid)
    recompute(backend, cid, latest_ref=latest)
    return backend.list_conversations(cid)


# ------------------------------------------------------------------ 总线服务


def _as_dict(row: ConversationRow) -> dict[str, Any]:
    return {
        "conversation_id": row.conversation_id,
        "started_at": row.started_at.isoformat(),
        "ended_at": row.ended_at.isoformat(),
        "message_count": row.message_count,
        "computed_at": row.computed_at.isoformat() if row.computed_at else None,
    }


def conversations(cid: str) -> list[dict[str, Any]]:
    """`memory.timeline.conversations`:确保最新后返回该角色的大会话段。"""
    library_id = _library_for(cid)
    if not library_id:
        return []
    with call("store.connect") as conn, open_library(library_id, conn=conn) as backend:
        if backend is None:
            return []
        rows = ensure_fresh(backend, cid)
        _commit(backend, conn)
        return [_as_dict(row) for row in rows]


def recompute_service(cid: str) -> dict[str, Any]:
    """`memory.timeline.recompute`:强制全量重算(CLI / 运维用)。"""
    library_id = _library_for(cid)
    if not library_id:
        return {"segments": 0, "reason": "角色未绑定记忆库"}
    with call("store.connect") as conn, open_library(library_id, conn=conn) as backend:
        if backend is None:
            return {"segments": 0, "reason": "记忆库不存在或未初始化"}
        count = recompute(backend, cid)
        _commit(backend, conn)
    return {"segments": count}


__all__ = [
    "MAX_GAP",
    "Segment",
    "cluster_points",
    "conversations",
    "ensure_fresh",
    "recompute",
    "recompute_service",
    "split_score",
]
