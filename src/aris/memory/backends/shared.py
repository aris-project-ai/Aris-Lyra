"""两套后端共用的纯逻辑：行映射与过滤条件拼装。

这些函数**不碰连接、不碰方言**——只做「把查出来的 dict 变成行类型」和
「把过滤参数拼成 SQL 片段」，两边都能用。方言差异（占位符、类型转换）留在各自实现里。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .base import ChunkRow, ConversationRow, EntityRow, EntryRow, FactRow


def _moment(value: Any) -> datetime | None:
    """把库里取出的时间值统一成 datetime（PG 给 datetime，lite 给字符串）。"""
    if value is None or isinstance(value, datetime):
        return value
    from .dialect import from_iso

    return from_iso(str(value))


def _required_moment(value: Any) -> datetime:
    """必填时间列 → datetime（列必填却为空时按数据损坏处理）。"""
    moment = _moment(value)
    assert moment is not None
    return moment


def _json(value: Any, default: Any = None) -> Any:
    """把库里取出的 JSON 值统一成 Python 对象（PG 给 dict，lite 给字符串）。"""
    if value is None:
        return default if default is not None else {}
    if isinstance(value, (dict, list)):
        return value
    from .dialect import from_json

    return from_json(str(value), default)


def _vector_literal(values: tuple[float, ...] | list[float]) -> str:
    """向量 → pgvector 字面量（不依赖 store 包，memory 自己拼）。"""
    return "[" + ",".join(f"{float(v):.8g}" for v in values) + "]"


def _embedding(value: Any) -> tuple[float, ...] | None:
    """库里的 embedding 列 → tuple[float, ...]；空或缺向量时返回 None。"""
    if value is None:
        return None
    try:
        vals = tuple(float(v) for v in value)
    except TypeError, ValueError:
        return None
    return vals or None


def _offset_of(value: Any) -> int | None:
    """从一个时间值里取 UTC 偏移（秒）。

    lite 的时间列是 ISO8601 TEXT（自带偏移），**不再单独存一列 `_off`**——
    同一件事存两遍就会漂移。PG 侧仍存 `_off` 列，因为 `timestamptz` 会把偏移丢掉。
    """
    moment = _moment(value)
    if moment is None or moment.tzinfo is None:
        return None
    offset = moment.utcoffset()
    return int(offset.total_seconds()) if offset is not None else None


def entry_from_row(row: dict[str, Any]) -> EntryRow:
    """库行 → `EntryRow`（两套方言的取值差异在这里收口）。"""
    return EntryRow(
        entry_id=str(row["entry_id"]),
        cid=str(row["cid"]),
        preset=str(row["preset"]),
        kind=str(row["kind"]),
        content=str(row["content"]),
        occurred_from=_required_moment(row["occurred_from"]),
        occurred_to=_moment(row.get("occurred_to")),
        occurred_from_tz=row.get("occurred_from_tz"),
        # lite 不存 `_off` 列：ISO8601 字符串自带偏移，从时间本身推导（不重复存一份真相）
        occurred_from_off=row.get("occurred_from_off") or _offset_of(row.get("occurred_from")),
        occurred_to_tz=row.get("occurred_to_tz"),
        occurred_to_off=row.get("occurred_to_off") or _offset_of(row.get("occurred_to")),
        brief=row.get("brief"),
        mood=row.get("mood"),
        importance=row.get("importance"),
        weight=int(row.get("weight") or 128),
        hit_count=int(row.get("hit_count") or 0),
        last_reinforced_at=_moment(row.get("last_reinforced_at")),
        session_id=row.get("session_id"),
        source_ref=_json(row.get("source_ref"), {}),
        schema_version=str(row.get("schema_version") or ""),
        pinned_at=_moment(row.get("pinned_at")),
        visibility=str(row.get("visibility") or "normal"),
        stale=bool(row.get("stale")),
        meta=_json(row.get("meta"), {}),
        created_at=_moment(row.get("created_at")),
        deleted_at=_moment(row.get("deleted_at")),
        embedding=_embedding(row.get("embedding")),
    )


def entity_from_row(row: dict[str, Any]) -> EntityRow:
    return EntityRow(
        entity_id=str(row["entity_id"]),
        cid=str(row["cid"]),
        type=str(row["type"]),
        name=str(row["name"]),
        aliases=list(_json(row.get("aliases"), [])),
        is_owner=bool(row.get("is_owner")),
        impression=row.get("impression"),
        importance=int(row.get("importance") or 50),
        importance_source=str(row.get("importance_source") or "default"),
        pinned_at=_moment(row.get("pinned_at")),
        first_seen=_moment(row.get("first_seen")),
        last_seen=_moment(row.get("last_seen")),
    )


def fact_from_row(row: dict[str, Any]) -> FactRow:
    return FactRow(
        fact_id=str(row["fact_id"]),
        cid=str(row["cid"]),
        subject_id=str(row["subject_id"]),
        predicate=str(row["predicate"]),
        confidence=float(row["confidence"]),
        source_kind=str(row["source_kind"]),
        weight=int(row["weight"]),
        valid_from=_required_moment(row["valid_from"]),
        object_entity_id=row.get("object_entity_id"),
        object_literal=row.get("object_literal"),
        evidence=row.get("evidence"),
        source_event_id=row.get("source_event_id"),
        updated_by=str(row.get("updated_by") or "extraction"),
        valence=row.get("valence"),
        status=str(row.get("status") or "active"),
        confirm_count=int(row.get("confirm_count") or 0),
        last_reinforced_at=_moment(row.get("last_reinforced_at")),
        valid_to=_moment(row.get("valid_to")),
        superseded_at=_moment(row.get("superseded_at")),
        created_at=_moment(row.get("created_at")),
    )


def chunk_from_row(row: dict[str, Any]) -> ChunkRow:
    return ChunkRow(
        chunk_id=str(row["chunk_id"]),
        cid=str(row["cid"]),
        content=str(row["content"]),
        message_from=_required_moment(row["message_from"]),
        session_id=row.get("session_id"),
        source_ref=_json(row.get("source_ref"), {}),
        message_to=_moment(row.get("message_to")),
        message_count=int(row.get("message_count") or 0),
        embedding_model=row.get("embedding_model"),
        created_at=_moment(row.get("created_at")),
        embedding=_embedding(row.get("embedding")),
    )


def conversation_from_row(row: dict[str, Any]) -> ConversationRow:
    return ConversationRow(
        conversation_id=str(row["conversation_id"]),
        cid=str(row["cid"]),
        started_at=_required_moment(row["started_at"]),
        ended_at=_required_moment(row["ended_at"]),
        message_count=int(row.get("message_count") or 0),
        computed_at=_moment(row.get("computed_at")),
        covers_upto_id=row.get("covers_upto_id"),
    )


__all__ = [
    "chunk_from_row",
    "conversation_from_row",
    "entity_from_row",
    "entry_from_row",
    "fact_from_row",
]
