"""主对话的记忆工具面:人物卡、事实、检索、回忆与笔记(`MEMORY.md` §7.2)。

两份上下文共用同一批函数:维护会话(事件抽取 / 两周记)直接用当前运行的后端,
主对话按 `ToolContext.cid` 打开记忆库(见 `scope.py`)。

**读写标注**:读工具 `read_only=True, concurrency_safe=True`;
写工具两者皆 `False`(随本轮串行,即使实验性并行开启也不放松)。
维护会话里的检索**不算命中**,不写库、不重置时钟、不计晋升。
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from ..core.tools import ToolContext, ToolSpec
from .backends.base import EntityRow
from .conf import get_memory_config
from .decay import entry_w_eff, should_promote
from .facts.writer import update_fact
from .notes import note_delete, note_read, note_search, note_write
from .scope import MemoryScope, commit, memory_scope
from .timeutil import parse_iso

# 印象自由段的长度上限(§5.4)
IMPRESSION_MAX_CHARS = 150
# 兜底检索一次取几条
_FALLBACK_LIMIT = 5
# 随机回忆一次最多看多少条候选事件
_RECALL_POOL = 500


# ------------------------------------------------------------------ 小工具


def _unavailable() -> dict[str, Any]:
    return {"error": "记忆库不存在或未初始化（先创建角色时选择新建 / 复用记忆库）"}


def _entry_eff(entry: Any, now: datetime) -> float:
    return entry_w_eff(entry, now)


# ------------------------------------------------------------------ 检索与命中


def _record_hits(scope: MemoryScope, items: list[Any], now: datetime) -> None:
    """真实检索命中:写 memory_hits + 续命 + 晋升判定(只在主对话调用)。

    维护会话的检索不算命中(`MEMORY.md` §4.3)。
    """
    from .maintain.run import current

    if current(scope.cid) is not None or scope.backend is None or scope.cid is None:
        return
    entry_ids = [item.item_id for item in items if item.entry is not None]
    if not entry_ids:
        return
    backend = scope.backend
    backend.record_hits(scope.cid, entry_ids, now)
    cfg = get_memory_config()
    for entry_id in entry_ids:
        entry = backend.get_entry(scope.cid, entry_id)
        if entry is None:
            continue
        days = backend.distinct_hit_days(
            scope.cid,
            entry_id,
            since=now - timedelta(days=cfg.weight.promote_window_days),
            # 刚写进去的这次命中也要算进窗口(until 是开区间)
            until=now + timedelta(seconds=1),
        )
        decision = should_promote(
            preset=entry.preset,
            kind=entry.kind,
            distinct_hit_days=days,
            distinct_days_required=cfg.weight.promote_distinct_days,
        )
        if decision.promote:
            backend.promote_entry(
                scope.cid, entry_id, preset=decision.to_preset.value, weight=decision.new_weight
            )


def memory_search(
    query: str,
    scope: str = "refined",
    limit: int = 5,
    time_from: str | None = None,
    time_to: str | None = None,
    _context: ToolContext | None = None,
) -> dict[str, Any]:
    """查记忆:refined 查事件 / 两周记,raw 查原文块。"""
    from .recall.query import embed_query
    from .recall.retrieve import retrieve
    from .recall.state import mark_search

    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        now = datetime.now(UTC)
        items = retrieve(
            scoped.backend,
            scoped.cid,
            query,
            scope=scope,
            limit=max(1, min(int(limit), 20)),
            query_vector=embed_query(query),
            since=parse_iso(time_from),
            until=parse_iso(time_to),
        )
        if scope == "refined":
            _record_hits(scoped, items, now)
        mark_search(scoped.cid, now)
        return {
            "results": [
                {
                    "id": item.item_id,
                    "kind": item.kind,
                    "content": item.content,
                    "occurred_from": item.occurred_from.isoformat(),
                    "sim": item.sim,
                    "w_eff": item.w_eff,
                }
                for item in items
            ]
        }


def memory_recall(limit: int = 2, _context: ToolContext | None = None) -> dict[str, Any]:
    """加权随机想起 1~2 条事件(不计命中、不写库)。"""
    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        now = datetime.now(UTC)
        entries = scoped.backend.fetch_entries(
            scoped.cid, kinds=("event",), visibility=("normal",), limit=_RECALL_POOL
        )
        pool = [(entry, _entry_eff(entry, now)) for entry in entries]
        pool = [(entry, weight) for entry, weight in pool if weight >= 8]
        if not pool:
            return {"results": []}
        size = max(1, min(int(limit), 2, len(pool)))
        picked = random.choices([entry for entry, _ in pool], weights=[w for _, w in pool], k=size)
        seen: set[str] = set()
        unique = []
        for entry in picked:
            if entry.entry_id not in seen:
                seen.add(entry.entry_id)
                unique.append(entry)
        return {
            "results": [
                {
                    "id": entry.entry_id,
                    "content": entry.content,
                    "brief": entry.brief,
                    "occurred_from": entry.occurred_from.isoformat(),
                }
                for entry in unique
            ],
            "hint": "你突然想起……",
        }


# ------------------------------------------------------------------ 浏览 / 打开


def memory_browse(
    time_from: str | None = None,
    time_to: str | None = None,
    limit: int = 20,
    _context: ToolContext | None = None,
) -> dict[str, Any]:
    """浏览记忆条目(时间倒序)。用 memory_open 看正文。"""
    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        entries = scoped.backend.fetch_entries(
            scoped.cid,
            since=parse_iso(time_from) or scoped.window_from,
            until=parse_iso(time_to) or scoped.window_to,
            limit=max(1, min(int(limit), 100)),
        )
        return {
            "entries": [
                {
                    "entry_id": entry.entry_id,
                    "kind": entry.kind,
                    "occurred_from": entry.occurred_from.isoformat(),
                    "brief": entry.brief or (entry.content or "")[:60],
                }
                for entry in entries
            ]
        }


def memory_open(entry_id: str, _context: ToolContext | None = None) -> dict[str, Any]:
    """打开一条记忆的完整正文与来源。"""
    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        entry = scoped.backend.get_entry(scoped.cid, entry_id)
        if entry is None:
            return {"error": f"没有这条记忆：{entry_id}"}
        return {
            "entry_id": entry.entry_id,
            "kind": entry.kind,
            "content": entry.content,
            "brief": entry.brief,
            "mood": entry.mood,
            "occurred_from": entry.occurred_from.isoformat(),
            "occurred_to": entry.occurred_to.isoformat() if entry.occurred_to else None,
            "importance": entry.importance,
            "source_ref": entry.source_ref,
        }


def memory_chunks(
    time_from: str | None = None,
    time_to: str | None = None,
    limit: int = 20,
    _context: ToolContext | None = None,
) -> dict[str, Any]:
    """列出一段时间内的原文块(raw 检索的载体;不写库)。"""
    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        chunks = scoped.backend.fetch_chunks(
            scoped.cid,
            since=parse_iso(time_from) or scoped.window_from,
            until=parse_iso(time_to) or scoped.window_to,
            limit=max(1, min(int(limit), 100)),
        )
        return {
            "chunks": [
                {
                    "chunk_id": chunk.chunk_id,
                    "message_from": chunk.message_from.isoformat(),
                    "message_to": chunk.message_to.isoformat() if chunk.message_to else None,
                    "message_count": chunk.message_count,
                    "content": chunk.content,
                }
                for chunk in chunks
            ]
        }


# ------------------------------------------------------------------ 写工具


def memory_mark_important(entry_id: str, _context: ToolContext | None = None) -> dict[str, Any]:
    """标为重要:预设改「重要」、基准抬到 2048(`entry_id` 来自 memory_search)。"""
    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        entry = scoped.backend.get_entry(scoped.cid, entry_id)
        if entry is None:
            return {"ok": False, "error": f"没有这条记忆:{entry_id}"}
        scoped.backend.patch_entry(scoped.cid, entry_id, preset="core", weight=2048, importance=1.0)
        commit(scoped)
        return {"ok": True, "entry_id": entry_id, "preset": "core", "weight": 2048}


# ------------------------------------------------------------------ 人物卡


def resolve_person(backend: Any, cid: str, who: str) -> tuple[EntityRow | None, str]:
    """先按 entity_id 直取，再按名字 / 别名解析（重名时必须用 id）。"""
    direct = backend.get_entity(cid, who)
    if direct is not None:
        return direct, ""
    matches = backend.find_entities_by_name(cid, who, types=("person",), limit=5)
    exact = [entity for entity in matches if entity.entity_id == who]
    if exact:
        return exact[0], ""
    if not matches:
        return None, f"没有找到人物:{who}"
    if len(matches) > 1:
        ids = ", ".join(entity.entity_id for entity in matches)
        return None, f"「{who}」对应多个实体,请用 entity_id:{ids}"
    return matches[0], ""


def _find_person(backend: Any, cid: str, name: str, limit: int) -> dict[str, Any]:
    from .recall.inject import _project_slots

    matches = backend.find_entities_by_name(cid, name, types=("person",), limit=max(1, limit))
    prominent_count = get_memory_config().card.prominent_count
    prominent = {entity.entity_id for entity in backend.list_entities(cid, limit=prominent_count)}
    matches.sort(
        key=lambda entity: (entity.entity_id in prominent, entity.importance), reverse=True
    )
    all_entities = {entity.entity_id: entity for entity in backend.list_entities(cid)}
    cards = []
    for entity in matches:
        slots = _project_slots(backend, cid, entity, all_entities)
        cards.append(
            {
                "entity_id": entity.entity_id,
                "name": entity.name,
                "importance": entity.importance,
                "is_prominent": entity.entity_id in prominent,
                "slots": [{"label": label, "value": value} for label, value, _ in slots],
                "impression": entity.impression,
                "last_seen": entity.last_seen.isoformat() if entity.last_seen else None,
            }
        )
    return {"people": cards}


def memory_find_person(
    name: str, limit: int = 5, _context: ToolContext | None = None
) -> dict[str, Any]:
    """查人物卡:实体 + 重要度 + 槽位 + 印象 + 最近互动;重要角色加权。"""
    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        return _find_person(scoped.backend, scoped.cid, name, limit)


def update_impression(backend: Any, cid: str, who: str, text: str) -> dict[str, Any]:
    """改自由段印象:≤150 字,写满必须重写压缩,不自动截断(§5.4)。"""
    entity, error = resolve_person(backend, cid, who)
    if entity is None:
        return {"ok": False, "error": error}
    clean = (text or "").strip()
    if len(clean) > IMPRESSION_MAX_CHARS:
        return {
            "ok": False,
            "error": f"印象最多 {IMPRESSION_MAX_CHARS} 字(现在 {len(clean)}),请重写压缩",
        }
    backend.upsert_entity(
        EntityRow(
            entity_id=entity.entity_id,
            cid=entity.cid,
            type=entity.type,
            name=entity.name,
            aliases=entity.aliases,
            is_owner=entity.is_owner,
            impression=clean,
            importance=entity.importance,
            importance_source=entity.importance_source,
            pinned_at=entity.pinned_at,
            first_seen=entity.first_seen,
            last_seen=entity.last_seen,
        )
    )
    return {"ok": True, "entity_id": entity.entity_id, "chars": len(clean)}


def set_importance(backend: Any, cid: str, who: str, value: int) -> dict[str, Any]:
    """改人物卡重要度(0~100);`importance_source=user` 只用于展示。"""
    entity, error = resolve_person(backend, cid, who)
    if entity is None:
        return {"ok": False, "error": error}
    score = int(value)
    if not 0 <= score <= 100:
        return {"ok": False, "error": "重要度必须在 0~100"}
    backend.upsert_entity(
        EntityRow(
            entity_id=entity.entity_id,
            cid=entity.cid,
            type=entity.type,
            name=entity.name,
            aliases=entity.aliases,
            is_owner=entity.is_owner,
            impression=entity.impression,
            importance=score,
            importance_source="user",
            pinned_at=entity.pinned_at,
            first_seen=entity.first_seen,
            last_seen=entity.last_seen,
        )
    )
    return {"ok": True, "entity_id": entity.entity_id, "importance": score}


def memory_update_impression(
    who: str, text: str, _context: ToolContext | None = None
) -> dict[str, Any]:
    """改自由段印象(工具入口)。"""
    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        result = update_impression(scoped.backend, scoped.cid, who, text)
        if result.get("ok"):
            commit(scoped)
        return result


def memory_set_importance(
    who: str, value: int, _context: ToolContext | None = None
) -> dict[str, Any]:
    """改人物卡重要度(工具入口)。"""
    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        result = set_importance(scoped.backend, scoped.cid, who, value)
        if result.get("ok"):
            commit(scoped)
        return result


def memory_update_fact(
    fact_id: str, _context: ToolContext | None = None, **changes: Any
) -> dict[str, Any]:
    """更正一条既有事实(新行 + 旧行 superseded);不确定就不要写。"""
    with memory_scope(_context) as scoped:
        if not scoped.usable:
            return _unavailable()
        assert scoped.backend is not None and scoped.cid is not None
        try:
            new_id = update_fact(scoped.backend, scoped.cid, fact_id, updated_by="model", **changes)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        commit(scoped)
        return {"ok": True, "old_fact_id": fact_id, "new_fact_id": new_id}


# ------------------------------------------------------------------ 笔记


def _cid(context: Any) -> str | None:
    return getattr(context, "cid", None)


def memory_note_write(
    content: str, note_id: str | None = None, _context: ToolContext | None = None
) -> dict[str, Any]:
    """新建 / 更新一条笔记(第一行即标题)。"""
    cid = _cid(_context)
    if not cid:
        return {"ok": False, "error": "没有当前角色"}
    return note_write(cid, content, note_id)


def memory_note_read(
    note_id: str, include_time: bool = False, _context: ToolContext | None = None
) -> dict[str, Any]:
    """读一条笔记;默认不返回时间。"""
    cid = _cid(_context)
    if not cid:
        return {"ok": False, "error": "没有当前角色"}
    return note_read(cid, note_id, include_time=include_time)


def memory_note_search(
    query: str | None = None,
    limit: int = 10,
    include_time: bool = False,
    _context: ToolContext | None = None,
) -> dict[str, Any]:
    """按子串搜笔记(空 query = 最近更新)。"""
    cid = _cid(_context)
    if not cid:
        return {"ok": False, "error": "没有当前角色"}
    return note_search(cid, query, limit=limit, include_time=include_time)


def memory_note_delete(note_id: str, _context: ToolContext | None = None) -> dict[str, Any]:
    """删一条笔记。"""
    cid = _cid(_context)
    if not cid:
        return {"ok": False, "error": "没有当前角色"}
    return note_delete(cid, note_id)


# ------------------------------------------------------------------ 声明


def _library_ready(context: Any) -> bool:
    """该角色的记忆库是否已初始化（未绑定就不把依赖库的工具摆给模型）。

    只决定**请求里的工具面**；执行授权仍由工具实现里的 memory_scope 负责。
    没有 cid（后台 / 工具页）时不显示，避免拿默认角色误判。
    """
    cid = getattr(context, "cid", None) if context is not None else None
    if not cid:
        return False
    try:
        from .library.registry import library_id_for

        return library_id_for(cid) is not None
    except Exception as exc:  # noqa: BLE001 —— 判定失败按不可用处理,不拖垮请求
        logger.debug(f"记忆工具可见性判定失败(cid={cid}):{exc}")
        return False


def _spec(
    name: str,
    description: str,
    properties: dict[str, Any],
    fn: Any,
    *,
    required: tuple[str, ...] = (),
    read_only: bool,
    needs_context: bool = True,
    needs_library: bool = True,
) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=description,
        parameters={
            "type": "object",
            "properties": properties,
            **({"required": list(required)} if required else {}),
        },
        fn=fn,
        owner="memory",
        needs_context=needs_context,
        enabled=True,
        read_only=read_only,
        concurrency_safe=read_only,  # 读可并行;写一律串行(fail-closed)
        is_enabled=_library_ready if needs_library else None,
    )


_TIME_FROM = {"type": "string", "description": "起始时间（ISO8601，可空）"}
_TIME_TO = {"type": "string", "description": "结束时间（ISO8601，可空）"}


def main_face_tools() -> list[ToolSpec]:
    """主对话的记忆工具声明(读 + 写,逐条标注)。"""
    return [
        _spec(
            "memory_search",
            "查记忆:refined 查事件与两周记,raw 查原文块。可以查很久以前、查某段时间。"
            "例:memory_search('上次说的预算', time_from='2026-11-01')。",
            {
                "query": {"type": "string"},
                "scope": {"type": "string", "enum": ["refined", "raw"]},
                "limit": {"type": "integer"},
                "time_from": _TIME_FROM,
                "time_to": _TIME_TO,
            },
            memory_search,
            required=("query",),
            read_only=True,
        ),
        _spec(
            "memory_recall",
            "随机想起 1~2 条过去的事(加权随机,不写库)。人也会突然想起。",
            {"limit": {"type": "integer"}},
            memory_recall,
            read_only=True,
        ),
        _spec(
            "memory_browse",
            "浏览记忆条目(时间倒序),用 memory_open 看正文。",
            {"time_from": _TIME_FROM, "time_to": _TIME_TO, "limit": {"type": "integer"}},
            memory_browse,
            read_only=True,
        ),
        _spec(
            "memory_open",
            "打开一条记忆的完整正文与来源。",
            {"entry_id": {"type": "string"}},
            memory_open,
            required=("entry_id",),
            read_only=True,
        ),
        _spec(
            "memory_chunks",
            "列出一段时间内的原文块(raw 检索的载体)。",
            {"time_from": _TIME_FROM, "time_to": _TIME_TO, "limit": {"type": "integer"}},
            memory_chunks,
            read_only=True,
        ),
        _spec(
            "memory_mark_important",
            "把一条记忆标为重要(entry_id 来自 memory_search),它会长期保留。",
            {"entry_id": {"type": "string"}},
            memory_mark_important,
            required=("entry_id",),
            read_only=False,
        ),
        _spec(
            "memory_find_person",
            "查人物卡:按名字或别名找已认识的人,返回 entity_id、重要度、槽位、印象、"
            "最近互动。写实体或改卡前先查。",
            {"name": {"type": "string"}, "limit": {"type": "integer"}},
            memory_find_person,
            required=("name",),
            read_only=True,
        ),
        _spec(
            "memory_update_impression",
            f"改人物卡自由段「我的印象」(最多 {IMPRESSION_MAX_CHARS} 字)。"
            "写满必须重写压缩。who 可给昵称或 entity_id(重名时用 id)。",
            {"who": {"type": "string"}, "text": {"type": "string"}},
            memory_update_impression,
            required=("who", "text"),
            read_only=False,
        ),
        _spec(
            "memory_set_importance",
            "改人物卡重要度(0~100)。who 可给昵称或 entity_id。",
            {"who": {"type": "string"}, "value": {"type": "integer"}},
            memory_set_importance,
            required=("who", "value"),
            read_only=False,
        ),
        _spec(
            "memory_update_fact",
            "更正一条既有事实(旧行 superseded,新行 active);不新增事实,不确定就不要写。",
            {
                "fact_id": {"type": "string"},
                "predicate": {"type": "string"},
                "object": {"type": "string"},
                "confidence": {"type": "number"},
                "evidence": {"type": "string"},
                "valence": {"type": ["number", "null"]},
            },
            memory_update_fact,
            required=("fact_id",),
            read_only=False,
        ),
        *notes_tools(),
    ]


def notes_tools() -> list[ToolSpec]:
    """角色笔记的 4 个常驻工具声明(每角色独立 SQLite,不进记忆库)。"""
    common_time = {"type": "boolean", "description": "是否返回创建 / 更新时间(默认不返回)"}
    return [
        _spec(
            "memory_note_write",
            "记笔记:一段纯文本,第一行会被当作标题。不传 note_id 是新建,传了是更新。"
            "适合「记一下」「别忘了」这类要长期留着的小事。",
            {
                "content": {"type": "string", "description": "完整内容(第一行是标题)"},
                "note_id": {"type": "string", "description": "要更新的笔记 id(可空)"},
            },
            memory_note_write,
            required=("content",),
            read_only=False,
            needs_library=False,
        ),
        _spec(
            "memory_note_read",
            "读一条笔记的完整内容。",
            {"note_id": {"type": "string"}, "include_time": common_time},
            memory_note_read,
            required=("note_id",),
            read_only=True,
            needs_library=False,
        ),
        _spec(
            "memory_note_search",
            "搜笔记(按内容子串;不传 query = 最近更新的几条)。",
            {
                "query": {"type": "string", "description": "关键词(可空)"},
                "limit": {"type": "integer", "description": "最多几条(默认 10)"},
                "include_time": common_time,
            },
            memory_note_search,
            read_only=True,
            needs_library=False,
        ),
        _spec(
            "memory_note_delete",
            "删一条笔记。",
            {"note_id": {"type": "string"}},
            memory_note_delete,
            required=("note_id",),
            read_only=False,
            needs_library=False,
        ),
    ]


__all__ = [
    "IMPRESSION_MAX_CHARS",
    "main_face_tools",
    "memory_browse",
    "memory_chunks",
    "memory_find_person",
    "memory_mark_important",
    "memory_note_delete",
    "memory_note_read",
    "memory_note_search",
    "memory_note_write",
    "memory_open",
    "memory_recall",
    "memory_search",
    "memory_set_importance",
    "memory_update_fact",
    "memory_update_impression",
    "notes_tools",
    "resolve_person",
    "set_importance",
    "update_impression",
]
