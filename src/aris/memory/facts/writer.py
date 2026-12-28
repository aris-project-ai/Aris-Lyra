"""事实的写入与更正(`MEMORY.md` §5.1 / §5.2)。

三条硬规矩:

- **一行是一条 claim,不是 truth**:允许不确定、允许冲突并存;
- **双时态**:`valid_from` / `valid_to` 是世界时间,`created_at` / `superseded_at` 是系统时间,
  **绝不用系统时间冒充世界时间**(不知道现实失效时间就留空);
- **单值谓词新值覆盖旧值**(旧行标 superseded),多值并存;再次确认只加 `confirm_count`
  并重置续命时钟,不改 `weight` 语义。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import TypedDict, Unpack, cast

from loguru import logger

from ..backends.base import FactRow, MemoryBackend
from ..decay import FACT_DECAY
from .predicates import is_single_value, validate

# 允许经 memory_update_fact 更正的字段(主体与 cid 不动:那是分区)
_UPDATABLE = (
    "predicate",
    "object_entity_id",
    "object_literal",
    "confidence",
    "evidence",
    "valence",
    "valid_from",
    "valid_to",
    "status",
)


class _FactFields(TypedDict, total=False):
    """`replace` 可直接覆盖的事实字段（`status` 由调用点固定写 active）。"""

    predicate: str
    object_entity_id: str | None
    object_literal: str | None
    confidence: float
    evidence: str | None
    valence: float | None
    valid_from: datetime
    valid_to: datetime | None


class _FactUpdate(_FactFields, total=False):
    """经 `update_fact` 允许更正的字段（`_UPDATABLE` 的类型视图）。"""

    status: str


def _same_object(fact: FactRow, object_entity_id: str | None, object_literal: str | None) -> bool:
    if object_entity_id is not None:
        return fact.object_entity_id == object_entity_id
    return object_literal is not None and fact.object_literal == object_literal


def write_fact(
    backend: MemoryBackend,
    cid: str,
    *,
    subject_id: str,
    predicate: str,
    confidence: float,
    source_kind: str,
    evidence: str,
    valid_from: datetime,
    object_entity_id: str | None = None,
    object_literal: str | None = None,
    source_event_id: str | None = None,
    valence: float | None = None,
    valid_to: datetime | None = None,
    updated_by: str = "extraction",
) -> tuple[str, bool]:
    """写一条事实;返回 `(fact_id, 是否只是确认已有)`。

    同一主体 + 谓词 + 对象已存在且 active → 只确认(不新增行)。
    """
    pred = validate(predicate)
    if not (evidence or "").strip():
        raise ValueError("事实缺 evidence(原话片段),不写")
    if object_entity_id is None and not object_literal:
        raise ValueError("事实必须有对象(实体或字面量)")
    if source_kind not in FACT_DECAY:
        source_kind = "stated"
    existing = backend.active_facts(cid, subject_id=subject_id, predicates=(pred,))
    same = next(
        (fact for fact in existing if _same_object(fact, object_entity_id, object_literal)), None
    )
    if same is not None:
        # 确认时间用「现在」:拿事件的世界时间去重置续命时钟会把它拨回过去
        backend.confirm_fact(cid, same.fact_id, when=datetime.now(UTC))
        return same.fact_id, True
    if is_single_value(pred):
        for old in existing:
            # superseded_at 是系统时间:我们何时不再相信,不是现实何时失效
            backend.supersede_fact(cid, old.fact_id, when=datetime.now(UTC))
    fact_id = backend.insert_fact(
        FactRow(
            fact_id="",
            cid=cid,
            subject_id=subject_id,
            predicate=pred,
            object_entity_id=object_entity_id,
            object_literal=object_literal,
            confidence=max(0.0, min(1.0, float(confidence))),
            source_kind=source_kind,
            evidence=evidence,
            source_event_id=source_event_id,
            updated_by=updated_by,
            valence=valence,
            weight=FACT_DECAY[source_kind].weight,
            valid_from=valid_from,
            valid_to=valid_to,
            last_reinforced_at=valid_from,
        )
    )
    return fact_id, False


def update_fact(
    backend: MemoryBackend,
    cid: str,
    fact_id: str,
    *,
    updated_by: str = "model",
    **changes: Unpack[_FactUpdate],
) -> str:
    """更正一条既有事实:旧行标 superseded,新行 active,返回新 `fact_id`。

    **不新增事实**:新事实仍只由抽取产生(§7.2)。`valid_from` 默认沿用旧行
    (更正通常是「写错了」而不是「现实变了」),要改就显式传。
    """
    old = backend.get_fact(cid, fact_id)
    if old is None:
        raise ValueError(f"事实不存在:{fact_id}")
    unknown = [key for key in changes if key not in _UPDATABLE]
    if unknown:
        raise ValueError(f"不能更正这些字段:{', '.join(unknown)}")
    values = {key: value for key, value in changes.items() if value is not None}
    if "predicate" in values:
        values["predicate"] = validate(str(values["predicate"]))
    moment = datetime.now(UTC)
    backend.supersede_fact(cid, fact_id, when=moment)
    patch = cast(_FactFields, values)
    new = replace(
        old,
        fact_id="",
        **patch,
        status="active",
        superseded_at=None,
        confirm_count=0,
        last_reinforced_at=moment,
        created_at=None,
        updated_by=updated_by,
    )
    new_id = backend.insert_fact(new)
    logger.info(f"事实已更正:{fact_id} → {new_id}(updated_by={updated_by})")
    return new_id


__all__ = ["update_fact", "write_fact"]
