"""实体消歧:归一化 → blocking → 判定 → 合并(`MEMORY.md` §5.3)。

判定两条路径,**任何功能都不以「存在决策模型」为前提**(§16):

1. **有决策模型**(`decision.toml` 配了 `model`):对候选对发一个布尔问题,阈值 0.7;
2. **没有**:字符串归一化 + 向量相似度,阈值 = **地板 + 偏移**。0.85 只是绝对值占位,
   不是校准值——embedding 空间各向异性很强,地板由模型 artifact 声明
   (`inference.embed.identity` 的 `similarity_floor`),换模型后绝对值立刻失效。

lite 没有向量:blocking 退化为归一化 + `aliases` 精确匹配,人工合并兜底。
"""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from loguru import logger

from aris.core.bus.inference.embed import identity as bus_inference_embed_identity
from aris.core.bus.inference.embed import run as bus_inference_embed_run

from ..backends.base import EntityRow, MemoryBackend
from ..decay import DEFAULT_FLOOR_OFFSET, DEFAULT_SIMILARITY_THRESHOLD, relative_threshold

# 首尾要剥掉的标点与空白(归一化第一步)
_TRIM = "\"'“”‘’、，。！？；：,.!?;:()（）[]【】「」『』{}<>《》 \t\r\n"
# 决策模型布尔判定的阈值(§5.3)
_DECISION_THRESHOLD = 0.7
# blocking 的宽松偏移:先多找几个候选,精判交给下一步
_BLOCK_OFFSET = 0.05
# blocking 最多看多少个同类型实体(避免全库两两比较)
_BLOCK_LIMIT = 50


def normalize(name: str) -> str:
    """归一化:去首尾标点 / 空白、ASCII 小写(第一步)。"""
    return name.strip().strip(_TRIM).lower()


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (na * nb)


def _similarity_floor() -> float:
    """当前 embedding 模型的相似度地板(拿不到就是 0,不猜)。"""
    if not bus_inference_embed_identity.bound:
        return 0.0
    try:
        return float((bus_inference_embed_identity() or {}).get("similarity_floor") or 0.0)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"读取相似度地板失败:{exc}")
        return 0.0


def _embed(texts: list[str]) -> list[list[float]] | None:
    """取向量;embedding 不可用时返回 None(走字符串路径)。"""
    if not bus_inference_embed_run.bound:
        return None
    try:
        return bus_inference_embed_run(texts)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"embedding 不可用,消歧退回字符串路径:{exc}")
        return None


@dataclass(frozen=True)
class Candidate:
    """一个可能指向同一实体的候选与它的相似度(无向量时为 None)。"""

    entity: EntityRow
    similarity: float | None = None


def find_candidates(
    backend: MemoryBackend, cid: str, name: str, *, entity_type: str, limit: int = 10
) -> list[Candidate]:
    """blocking:精确 / 别名匹配 + (full)向量相似候选。**只在同一 cid、同一 type 内**。

    跨类型绝不合并:地名和人名可以同名,合并就是错的。
    """
    found = backend.find_entities_by_name(cid, name, types=(entity_type,), limit=limit)
    result: dict[str, Candidate] = {entity.entity_id: Candidate(entity) for entity in found}
    others = [
        entity
        for entity in backend.list_entities(cid, limit=_BLOCK_LIMIT)
        if entity.type == entity_type and entity.entity_id not in result
    ]
    if others:
        vectors = _embed([name, *[entity.name for entity in others]])
        if vectors:
            floor = _similarity_floor()
            block_threshold = max(
                floor, relative_threshold(similarity_floor=floor, offset=_BLOCK_OFFSET)
            )
            for entity, vector in zip(others, vectors[1:], strict=True):
                similarity = _cosine(vectors[0], vector)
                if similarity >= block_threshold:
                    result[entity.entity_id] = Candidate(entity, similarity)
    return list(result.values())[:limit]


# ------------------------------------------------------------------ 判定


def _decision_same(name_a: str, name_b: str) -> bool | None:
    """有决策模型时返回布尔;没有 / 失败返回 None(调用方走规则路径)。

    `decision.toml` 的 `model` 为空 = 没配决策模型。失败不抛:契约要求降级。
    """
    from ...infra.toml import config_path

    path = config_path("decision.toml")
    if path is None or not path.exists():
        return None
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logger.debug(f"decision.toml 读不出模型引用:{exc}")
        return None
    ref = str(data.get("model") or "")
    if not ref:
        return None
    # 本地决策模型冷启动可能 20~30 秒,2 秒必然超时;由配置给超时。
    timeout_s = float(data.get("timeout_s", 60.0) or 60.0)
    try:
        from ...core.llm.config import load_providers
        from ...core.llm.decision import DecisionQuestion, decide
        from ...infra.settings import get_settings

        providers = load_providers(get_settings().llm_providers_file)
        answers = decide(
            providers,
            ref,
            state=f"名字 A:{name_a}\n名字 B:{name_b}",
            questions=[
                DecisionQuestion(
                    qid="same",
                    qtype="noul",
                    instructions="这两个名字是否指同一个人或同一个实体?",
                )
            ],
            timeout_s=timeout_s,
        )
        answer = answers.get("same")
        if answer is None or answer.value is None:
            return None
        return float(answer.value) >= _DECISION_THRESHOLD
    except Exception as exc:  # noqa: BLE001 —— 决策失败降级到规则
        logger.debug(f"决策模型判定失败,降级到规则路径:{exc}")
        return None


def same_entity(name_a: str, name_b: str, *, similarity: float | None = None) -> bool:
    """两个名字是否指同一实体:决策模型优先,否则地板 + 偏移(§5.3 第 3 步)。"""
    decided = _decision_same(name_a, name_b)
    if decided is not None:
        return decided
    if similarity is not None:
        threshold = relative_threshold(
            similarity_floor=_similarity_floor(),
            threshold=DEFAULT_SIMILARITY_THRESHOLD,
            offset=DEFAULT_FLOOR_OFFSET,
        )
        return similarity >= threshold
    return normalize(name_a) == normalize(name_b)


# ------------------------------------------------------------------ 合并


def _merge_aliases(canonical: EntityRow, other: EntityRow) -> list[str]:
    """别名合并:两边都留,去掉与 canonical 主名相同的。"""
    merged: list[str] = []
    for alias in [*canonical.aliases, other.name, *other.aliases]:
        clean = str(alias).strip()
        if clean and clean != canonical.name and clean not in merged:
            merged.append(clean)
    return merged


@dataclass
class MergeStats:
    """一次合并的结果(测试与日志用)。"""

    merged: int = 0
    identities: int = 0
    facts: int = 0
    links: int = 0


def _source_label(backend: MemoryBackend, cid: str, entity: EntityRow) -> str:
    """来源标签:平台-账号(没有身份时退回实体名)。"""
    rows = backend.list_identities(cid, entity.entity_id)
    if not rows:
        return entity.name
    row = rows[0]
    platform = str(row.get("platform") or "").strip()
    account = str(row.get("account_id") or row.get("nickname") or "").strip()
    label = f"{platform}-{account}".strip("-")
    return label or entity.name


# 多来源印象的存储上限:注入仍按 150 截断,这里只防无限膨胀
IMPRESSION_STORAGE_MAX = 2000


def merge_impressions(
    backend: MemoryBackend, cid: str, canonical: EntityRow, other: EntityRow
) -> str | None:
    """两段印象都留、各自标来源;只有一段时原样保留。

    反复合并会让标签嵌套,这是有意的取舍:宁可留下出处,也不悄悄丢内容;
    真正清理由用户或模型重写(free text 本来就是长尾)。
    """
    texts = [
        (entity, (entity.impression or "").strip())
        for entity in (canonical, other)
        if (entity.impression or "").strip()
    ]
    if not texts:
        return None
    if len(texts) == 1:
        return texts[0][1]
    blocks = [
        f"{_source_label(backend, cid, entity)} {entity.name}\n{text}" for entity, text in texts
    ]
    merged = "\n\n".join(blocks)
    if len(merged) > IMPRESSION_STORAGE_MAX:
        logger.warning(f"合并印象超过存储上限 {IMPRESSION_STORAGE_MAX} 字,截断;请尽快重写压缩")
        merged = merged[:IMPRESSION_STORAGE_MAX]
    return merged


def merge_entities(
    backend: MemoryBackend,
    cid: str,
    canonical_id: str,
    other_ids: list[str],
    *,
    now: datetime | None = None,
) -> MergeStats:
    """把 `other_ids` 合并进 canonical:改绑身份 / 事实 / 事件关联,再删旧行。

    印象规则(§5.4 / §7.5⑤,2026-12-20 定):两边都有印象时**两段都留并标来源**,
    不机械拼接、也不要求立刻重写;150 字只约束模型经 `memory_update_impression`
    写新印象,注入时照旧按 150 截断。存储另有宽松上限(`IMPRESSION_STORAGE_MAX`),
    防止反复合并无限膨胀。
    """
    moment = now or datetime.now(UTC)
    stats = MergeStats()
    canonical = backend.get_entity(cid, canonical_id)
    if canonical is None:
        raise ValueError(f"canonical 实体不存在:{canonical_id}")
    for other_id in other_ids:
        if other_id == canonical_id:
            continue
        other = backend.get_entity(cid, other_id)
        if other is None:
            logger.warning(f"合并目标不存在,跳过:{other_id}")
            continue
        aliases = _merge_aliases(canonical, other)
        impression = merge_impressions(backend, cid, canonical, other)
        importance = max(canonical.importance, other.importance)
        is_owner = canonical.is_owner or other.is_owner
        last_seen = max(
            [stamp for stamp in (canonical.last_seen, other.last_seen) if stamp is not None],
            default=None,
        )
        stats.identities += backend.reassign_identities(cid, other_id, canonical_id)
        stats.facts += backend.reassign_facts(cid, other_id, canonical_id)
        stats.links += backend.reassign_event_entities(other_id, canonical_id)
        # 先删旧行再设 canonical 的 is_owner:否则部分唯一索引会撞车
        backend.delete_entity(cid, other_id)
        canonical = replace(
            canonical,
            aliases=aliases,
            impression=impression,
            importance=importance,
            is_owner=is_owner,
            last_seen=last_seen or moment,
        )
        backend.upsert_entity(canonical)
        stats.merged += 1
    return stats


__all__ = [
    "IMPRESSION_STORAGE_MAX",
    "Candidate",
    "MergeStats",
    "find_candidates",
    "merge_entities",
    "merge_impressions",
    "normalize",
    "same_entity",
]
