"""检索五步：候选 → RRF → 重排 → MMR → 返回（MEMORY.md §7.1）。

本模块只读：不写 `memory_hits`、不改 `weight`、不做注入。真实 `memory_search`
命中写库与晋升属于工具 / 服务用例（§4.3）；兜底检索、随机回忆、维护会话都不写命中。

两条通路共用同一套五步，差别只有候选来源：

- `refined`：事件走向量，总结 / 两周记走关键词 + 时间；重排带 `w_eff`。
- `raw`：原文块向量 + 关键词；没有 `weight` / `w_eff`，不套记忆衰减项，
  可见性也不继承提炼条目的 sealed/hidden（原文块没有 visibility 列）。

lite 无向量：向量通路抛 `NotImplementedError` 时自动退回关键词；
MMR 的 doc-doc 相似度在 lite 和 full 缺向量时都回退 trigram/Jaccard。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from ..backends.base import ChunkRow, EntryRow, MemoryBackend
from ..conf import RetrievalConfig
from ..decay import effective_for_preset, is_retrievable

# refined 检索允许的可见性：private 可主动检索，sealed/hidden 不进 refined。
_REFINED_VISIBILITY = ("normal", "private")
# refined 关键词通路只查总结类产物（事件走向量，不重复查关键词）。
# 记忆库只存两周记这一种总结（compact 摘要只留在会话历史）。
_FORTNIGHTLY_KIND = "fortnightly_journal"
_SUMMARY_KINDS = (_FORTNIGHTLY_KIND,)
# refined 向量通路只查事件（唯一逐条向量化的提炼物）。
_EVENT_KINDS = ("event",)


@dataclass(frozen=True)
class RetrievedItem:
    """一条检索结果（refined 与 raw 共用；raw 的 `w_eff` 为 None）。"""

    item_id: str
    kind: str
    content: str
    occurred_from: datetime
    occurred_to: datetime | None = None
    source_ref: dict[str, Any] = field(default_factory=dict)
    session_id: str | None = None
    weight: int | None = None
    sim: float | None = None
    w_eff: float | None = None
    entry: EntryRow | None = None
    chunk: ChunkRow | None = None
    route: str = ""


@dataclass
class _Candidate:
    """候选池里的一条：保留各通路的 rank 与原始分数，融合时再算 RRF。"""

    key: str
    item: RetrievedItem
    ranks: dict[str, int] = field(default_factory=dict)
    sims: list[float] = field(default_factory=list)
    text: str = ""
    embedding: tuple[float, ...] | None = None
    w_eff: float | None = None
    occurred_from: datetime | None = None
    last_reinforced_at: datetime | None = None
    pinned_at: datetime | None = None


def _trigrams(text: str) -> set[str]:
    """文本的 trigram 集合（去空白；不足 3 字时用整段兜底）。"""
    cleaned = re.sub(r"\s+", "", text or "")
    if len(cleaned) < 3:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 3] for i in range(len(cleaned) - 2)}


def _jaccard(a: set[str], b: set[str]) -> float:
    """Jaccard 相似度；任一为空返回 0。"""
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    """两个向量的余弦相似度；维度不一致或零向量返回 0。"""
    if len(a) != len(b) or not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (na * nb)


def _text_similarity(a: _Candidate, b: _Candidate) -> float:
    """候选间相似度：都有向量时用余弦，否则回退 trigram Jaccard。"""
    if a.embedding is not None and b.embedding is not None:
        return max(0.0, _cosine(a.embedding, b.embedding))
    return _jaccard(_trigrams(a.text), _trigrams(b.text))


def _aware(moment: datetime, *, assume_utc: bool = False) -> datetime:
    """naive → aware（now 按本地时区、库里的时刻按 UTC），避免相减抛 TypeError。"""
    if moment.tzinfo is not None:
        return moment
    if assume_utc:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone()


def _entry_w_eff(entry: EntryRow, now: datetime) -> float:
    """条目的有效权重：pinned 按基准值算（不衰减由注入层保证，这里只给重排分）。"""
    last = _aware(entry.last_reinforced_at or entry.occurred_from, assume_utc=True)
    try:
        return effective_for_preset(
            entry.preset, now=now, last_reinforced_at=last, weight=entry.weight
        )
    except ValueError:
        # 未知预设（旧数据 / 手改库）：用基准权重本身，不让一条坏数据拖垮整次检索。
        logger.warning(f"条目 {entry.entry_id} 的 preset={entry.preset!r} 未知，w_eff 按 weight 计")
        return float(entry.weight)


def _is_pinned(entry: EntryRow) -> bool:
    return entry.pinned_at is not None


def _entry_retrievable(entry: EntryRow, w_eff: float) -> bool:
    """refined 可检索判定：未删、可见性允许、且未消失（pin 除外）。"""
    if entry.deleted_at is not None:
        return False
    if entry.visibility not in _REFINED_VISIBILITY:
        return False
    return _is_pinned(entry) or is_retrievable(w_eff)


def _rrf_scores(candidates: list[_Candidate], k: int) -> dict[str, float]:
    """RRF 融合：同一候选多路命中时累加 `1/(k+rank)`（rank 从 1 起）。"""
    scores: dict[str, float] = {}
    for cand in candidates:
        total = 0.0
        for rank in cand.ranks.values():
            total += 1.0 / (k + rank)
        scores[cand.key] = total
    return scores


def _normalize(values: dict[str, float]) -> dict[str, float]:
    """把分数归一化到 [0, 1]（max 为 0 时全 0）；重排的 `rel`/`norm(w_eff)` 都过这里。"""
    if not values:
        return {}
    peak = max(values.values())
    if peak <= 0:
        return dict.fromkeys(values, 0.0)
    return {key: value / peak for key, value in values.items()}


def _mmr_select(
    pool: list[_Candidate],
    relevance: dict[str, float],
    *,
    limit: int,
    mmr_lambda: float,
) -> list[_Candidate]:
    """MMR 选样：每步选 `λ*rel - (1-λ)*max_sim(已选)` 最大者。

    第一名没有已选集合，直接按 relevance 取最高（稳定 tie-break：id 降序预排）。
    """
    remaining = list(pool)
    selected: list[_Candidate] = []
    while remaining and len(selected) < limit:
        best: _Candidate | None = None
        best_score = -math.inf
        for cand in remaining:
            rel = relevance.get(cand.key, 0.0)
            redundancy = max((_text_similarity(cand, picked) for picked in selected), default=0.0)
            score = mmr_lambda * rel - (1.0 - mmr_lambda) * redundancy
            # 浮点相等时按 key 降序兜底，保证两次查询顺序一致（保 KV cache 前缀）。
            if score > best_score or (
                score == best_score and best is not None and cand.key > best.key
            ):
                best = cand
                best_score = score
        if best is None:
            break
        selected.append(best)
        remaining = [c for c in remaining if c.key != best.key]
    return selected


def _entry_candidate(entry: EntryRow, now: datetime, *, route: str) -> _Candidate | None:
    """把 EntryRow 转成候选；不可检索（删 / sealed / 消失）返回 None。"""
    w_eff = _entry_w_eff(entry, now)
    if not _entry_retrievable(entry, w_eff):
        return None
    item = RetrievedItem(
        item_id=entry.entry_id,
        kind=entry.kind,
        content=entry.content,
        occurred_from=entry.occurred_from,
        occurred_to=entry.occurred_to,
        source_ref=dict(entry.source_ref),
        session_id=entry.session_id,
        weight=entry.weight,
        w_eff=w_eff,
        entry=entry,
        route=route,
    )
    return _Candidate(
        key=f"entry:{entry.entry_id}",
        item=item,
        text=entry.content,
        embedding=entry.embedding,
        w_eff=w_eff,
        occurred_from=entry.occurred_from,
        last_reinforced_at=entry.last_reinforced_at or entry.occurred_from,
        pinned_at=entry.pinned_at,
    )


def _chunk_candidate(chunk: ChunkRow, *, route: str) -> _Candidate:
    """把 ChunkRow 转成候选；raw 没有 w_eff（None），排序另走时间口径。"""
    item = RetrievedItem(
        item_id=chunk.chunk_id,
        kind="raw",
        content=chunk.content,
        occurred_from=chunk.message_from,
        occurred_to=chunk.message_to,
        source_ref=dict(chunk.source_ref),
        session_id=chunk.session_id,
        chunk=chunk,
        route=route,
    )
    return _Candidate(
        key=f"chunk:{chunk.chunk_id}",
        item=item,
        text=chunk.content,
        embedding=chunk.embedding,
        occurred_from=chunk.message_from,
    )


def _merge_candidates(routes: list[tuple[str, list[_Candidate]]]) -> list[_Candidate]:
    """按 key 合并多路同 id 候选：rank 各记一笔，文本/向量取首个非空。"""
    merged: dict[str, _Candidate] = {}
    for route, cands in routes:
        for rank, cand in enumerate(cands, start=1):
            existing = merged.get(cand.key)
            if existing is None:
                cand.ranks[route] = rank
                merged[cand.key] = cand
            else:
                existing.ranks[route] = rank
                if existing.embedding is None and cand.embedding is not None:
                    existing.embedding = cand.embedding
                if not existing.sims and cand.sims:
                    existing.sims = list(cand.sims)
    return list(merged.values())


def retrieve(
    backend: MemoryBackend,
    cid: str,
    query: str,
    *,
    scope: str = "refined",
    limit: int = 5,
    query_vector: list[float] | None = None,
    now: datetime | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    retrieval: RetrievalConfig | None = None,
    fortnightly_enabled: bool = True,
) -> list[RetrievedItem]:
    """检索五步入口：候选 → RRF → 重排 → MMR → 返回（只读）。

    - `refined`：事件向量 + 总结 / 两周记关键词；图路候选归 T12，本函数只预留口。
    - `raw`：原文块向量 + 关键词；时间按消息范围重叠，排序不套 w_eff。
    - lite 无向量时自动退回关键词；缺 query_vector 或向量通路为空都同样降级。
    - `fortnightly_enabled=False`（两周记总开关关掉）时 refined 关键词通路不再查两周记
      （`MEMORY.md` §6.1 / §9.3：关了就不该还能搜到）。
    """
    if scope not in ("refined", "raw"):
        raise ValueError(f"未知 scope {scope!r}（可选：refined / raw）")
    if limit <= 0:
        return []
    when = datetime.now(UTC) if now is None else _aware(now)
    cfg = retrieval or RetrievalConfig()
    candidate_limit = max(30, limit * 3, cfg.rrf_k)
    routes: list[tuple[str, list[_Candidate]]] = []
    if scope == "refined":
        routes = _refined_routes(
            backend,
            cid,
            query,
            query_vector=query_vector,
            now=when,
            since=since,
            until=until,
            cfg=cfg,
            candidate_limit=candidate_limit,
            fortnightly_enabled=fortnightly_enabled,
        )
    else:
        routes = _raw_routes(
            backend,
            cid,
            query,
            query_vector=query_vector,
            since=since,
            until=until,
            candidate_limit=candidate_limit,
        )
    pool = _merge_candidates(routes)
    if not pool:
        return []
    rrf = _rrf_scores(pool, cfg.rrf_k)
    rel_rrf = _normalize(rrf)
    if scope == "refined":
        relevance = _rerank_refined(pool, rel_rrf=rel_rrf, weight_lambda=cfg.weight_lambda)
    else:
        relevance = rel_rrf
    picked = _mmr_select(pool, relevance, limit=limit, mmr_lambda=cfg.mmr_lambda)
    return [_finalize_item(cand) for cand in picked]


def _refined_routes(
    backend: MemoryBackend,
    cid: str,
    query: str,
    *,
    query_vector: list[float] | None,
    now: datetime,
    since: datetime | None,
    until: datetime | None,
    cfg: RetrievalConfig,
    candidate_limit: int,
    fortnightly_enabled: bool = True,
) -> list[tuple[str, list[_Candidate]]]:
    """refined 候选：事件向量 + 总结关键词（图路留口，T12 接）。"""
    routes: list[tuple[str, list[_Candidate]]] = []
    summary_kinds = (
        _SUMMARY_KINDS
        if fortnightly_enabled
        else tuple(k for k in _SUMMARY_KINDS if k != _FORTNIGHTLY_KIND)
    )
    # 事件向量通路（lite 抛 NotImplementedError 属于预期降级，不算错误）
    if query_vector:
        try:
            hits = backend.search_entries_by_vector(
                cid,
                query_vector,
                kinds=_EVENT_KINDS,
                limit=candidate_limit,
                since=since,
                until=until,
            )
        except NotImplementedError:
            hits = []
        cands: list[_Candidate] = []
        for entry, distance in hits:
            cand = _entry_candidate(entry, now, route="entry_vector")
            if cand is not None:
                cand.sims.append(max(0.0, 1.0 - float(distance)))
                cands.append(cand)
        if cands:
            routes.append(("entry_vector", cands))
    # 总结 / 两周记关键词通路（时间直取也走这条：since/until 已在后端过滤）。
    # 空元组 = 一条都不许查；不能把它当「不过滤」传给后端（那会放出全部条目）。
    if summary_kinds:
        try:
            kw_hits = backend.search_entries_by_keyword(
                cid, query, kinds=summary_kinds, limit=candidate_limit, since=since, until=until
            )
        except Exception as exc:  # noqa: BLE001 —— 关键词通路失败不拖垮整次检索，只降级
            logger.warning(f"refined 关键词通路失败，降级为仅向量：{exc}")
            kw_hits = []
        kw_cands: list[_Candidate] = []
        for entry, score in kw_hits:
            cand = _entry_candidate(entry, now, route="entry_keyword")
            if cand is not None:
                cand.sims.append(float(score))
                kw_cands.append(cand)
        if kw_cands:
            routes.append(("entry_keyword", kw_cands))
    return routes


def _raw_routes(
    backend: MemoryBackend,
    cid: str,
    query: str,
    *,
    query_vector: list[float] | None,
    since: datetime | None,
    until: datetime | None,
    candidate_limit: int,
) -> list[tuple[str, list[_Candidate]]]:
    """raw 候选：原文块向量 + 关键词（lite 无向量自动退回关键词）。"""
    routes: list[tuple[str, list[_Candidate]]] = []
    if query_vector:
        try:
            hits = backend.search_chunks_by_vector(
                cid, query_vector, limit=candidate_limit, since=since, until=until
            )
        except NotImplementedError:
            hits = []
        cands: list[_Candidate] = []
        for chunk, distance in hits:
            cand = _chunk_candidate(chunk, route="chunk_vector")
            cand.sims.append(max(0.0, 1.0 - float(distance)))
            cands.append(cand)
        if cands:
            routes.append(("chunk_vector", cands))
    try:
        kw_hits = backend.search_chunks_by_keyword(
            cid, query, limit=candidate_limit, since=since, until=until
        )
    except Exception as exc:  # noqa: BLE001 —— 同 refined，关键词失败只降级
        logger.warning(f"raw 关键词通路失败，降级为仅向量：{exc}")
        kw_hits = []
    kw_cands: list[_Candidate] = []
    for chunk, score in kw_hits:
        cand = _chunk_candidate(chunk, route="chunk_keyword")
        cand.sims.append(float(score))
        kw_cands.append(cand)
    if kw_cands:
        routes.append(("chunk_keyword", kw_cands))
    return routes


def _rerank_refined(
    pool: list[_Candidate],
    *,
    rel_rrf: dict[str, float],
    weight_lambda: float,
) -> dict[str, float]:
    """refined 重排：`weight_lambda*rel + (1-weight_lambda)*norm(w_eff)`。

    pinned 条目不衰减：直接给满分 norm（契约 §4.4 pin 直接进关键块）。
    """
    w_values = {cand.key: (cand.w_eff or 0.0) for cand in pool}
    w_norm = _normalize(w_values)
    out: dict[str, float] = {}
    for cand in pool:
        rel = rel_rrf.get(cand.key, 0.0)
        w = 1.0 if cand.pinned_at is not None else w_norm.get(cand.key, 0.0)
        out[cand.key] = weight_lambda * rel + (1.0 - weight_lambda) * w
    return out


def _finalize_item(cand: _Candidate) -> RetrievedItem:
    """把候选的最终 sim / w_eff 写回结果项（raw 的 w_eff 保持 None）。"""
    sim = max(cand.sims) if cand.sims else None
    w_eff = cand.w_eff if cand.item.entry is not None else None
    return RetrievedItem(
        item_id=cand.item.item_id,
        kind=cand.item.kind,
        content=cand.item.content,
        occurred_from=cand.item.occurred_from,
        occurred_to=cand.item.occurred_to,
        source_ref=cand.item.source_ref,
        session_id=cand.item.session_id,
        weight=cand.item.weight,
        sim=sim,
        w_eff=w_eff,
        entry=cand.item.entry,
        chunk=cand.item.chunk,
        route=cand.item.route,
    )


__all__ = ["RetrievedItem", "retrieve"]
