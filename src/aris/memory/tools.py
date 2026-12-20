"""主对话的记忆工具面:人物卡与事实的读写(`MEMORY.md` §7.2)。

工具函数本身不 provide 成总线服务:声明经 `memory.ai_tools` 交给 behavior,
执行由工具注册表负责。

两类上下文共用同一批函数:

- 主对话:靠 `ToolContext.cid` → `memory.library_for` → 打开记忆库;
- 维护会话(事件抽取 / 两周记):当前维护运行已持后端,直接用它
  (见 `maintain/run.py`),不再开一次库。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from ..core import call, has_service
from ..core.tools import ToolContext, ToolSpec
from .backends.base import EntityRow, MemoryBackend
from .conf import get_memory_config
from .facts.writer import update_fact
from .library.registry import open_library
from .notes import note_delete, note_read, note_search, note_write

# 印象自由段的长度上限(§5.4)
IMPRESSION_MAX_CHARS = 150


@contextmanager
def _open(context: ToolContext | None) -> Iterator[tuple[MemoryBackend, Any] | None]:
    """主对话路径:按 cid 打开记忆库;库不存在 / 未绑定 → None(调用方降级)。"""
    cid = context.cid if context is not None else None
    if not cid or not has_service("memory.library_for"):
        yield None
        return
    library_id = call("memory.library_for", cid)
    if not library_id:
        yield None
        return
    with call("store.connect") as conn, open_library(library_id, conn=conn) as backend:
        yield (backend, conn) if backend is not None else None


def _commit(backend: MemoryBackend, conn: Any) -> None:
    if backend.backend == "lite":
        backend._conn.commit()
    else:
        conn.commit()


def resolve_person(backend: MemoryBackend, cid: str, who: str) -> tuple[EntityRow | None, str]:
    """按 `entity_id` 或名字 / 别名找一个 person;返回 `(实体, 错误文本)`。

    重名时要求用 id(契约 §15):昵称不是唯一标识。
    """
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


def find_person(backend: MemoryBackend, cid: str, name: str, limit: int = 5) -> dict[str, Any]:
    """查人物卡:实体 + 重要度 + 槽位 + 印象 + 最近互动;重要角色加权。"""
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


def update_impression(backend: MemoryBackend, cid: str, who: str, text: str) -> dict[str, Any]:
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


def set_importance(backend: MemoryBackend, cid: str, who: str, value: int) -> dict[str, Any]:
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


# ------------------------------------------------------------------ 工具实现(总线/维护两用)


def memory_find_person(name: str, limit: int = 5, _context: ToolContext | None = None) -> dict:
    """查人物卡(主对话与维护会话共用)。"""
    from .maintain.run import current

    run = current()
    if run is not None:
        return find_person(run.backend, run.cid, name, limit)
    with _open(_context) as opened:
        if opened is None:
            return {"error": "记忆库不存在或未初始化"}
        backend, _conn = opened
        assert _context is not None and _context.cid is not None
        return find_person(backend, _context.cid, name, limit)


def memory_update_impression(who: str, text: str, _context: ToolContext | None = None) -> dict:
    """改人物卡印象(≤150 字)。"""
    with _open(_context) as opened:
        if opened is None:
            return {"ok": False, "error": "记忆库不存在或未初始化"}
        backend, conn = opened
        assert _context is not None and _context.cid is not None
        result = update_impression(backend, _context.cid, who, text)
        if result.get("ok"):
            _commit(backend, conn)
        return result


def memory_set_importance(who: str, value: int, _context: ToolContext | None = None) -> dict:
    """改人物卡重要度(0~100)。"""
    with _open(_context) as opened:
        if opened is None:
            return {"ok": False, "error": "记忆库不存在或未初始化"}
        backend, conn = opened
        assert _context is not None and _context.cid is not None
        result = set_importance(backend, _context.cid, who, value)
        if result.get("ok"):
            _commit(backend, conn)
        return result


def memory_update_fact(fact_id: str, _context: ToolContext | None = None, **changes: Any) -> dict:
    """更正一条既有事实(新行 + 旧行 superseded);不确定就不要写。"""
    with _open(_context) as opened:
        if opened is None:
            return {"ok": False, "error": "记忆库不存在或未初始化"}
        backend, conn = opened
        assert _context is not None and _context.cid is not None
        try:
            new_id = update_fact(backend, _context.cid, fact_id, updated_by="model", **changes)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        _commit(backend, conn)
        return {"ok": True, "old_fact_id": fact_id, "new_fact_id": new_id}


# ------------------------------------------------------------------ 角色笔记(常驻工具)


def _cid(context: ToolContext | None) -> str | None:
    return context.cid if context is not None else None


def memory_note_write(content: str, note_id: str | None = None, _context=None) -> dict:
    """新建 / 更新一条笔记(第一行即标题)。"""
    cid = _cid(_context)
    if not cid:
        return {"ok": False, "error": "没有当前角色"}
    return note_write(cid, content, note_id)


def memory_note_read(note_id: str, include_time: bool = False, _context=None) -> dict:
    """读一条笔记;默认不返回时间。"""
    cid = _cid(_context)
    if not cid:
        return {"ok": False, "error": "没有当前角色"}
    return note_read(cid, note_id, include_time=include_time)


def memory_note_search(
    query: str | None = None, limit: int = 10, include_time: bool = False, _context=None
) -> dict:
    """按子串搜笔记(空 query = 最近更新)。"""
    cid = _cid(_context)
    if not cid:
        return {"ok": False, "error": "没有当前角色"}
    return note_search(cid, query, limit=limit, include_time=include_time)


def memory_note_delete(note_id: str, _context=None) -> dict:
    """删一条笔记。"""
    cid = _cid(_context)
    if not cid:
        return {"ok": False, "error": "没有当前角色"}
    return note_delete(cid, note_id)


def notes_tools() -> list[ToolSpec]:
    """角色笔记的 4 个常驻工具声明(每角色独立 SQLite,不进记忆库)。"""
    common_time = {
        "type": "boolean",
        "description": "是否返回创建 / 更新时间(默认不返回)",
    }
    return [
        ToolSpec(
            name="memory_note_write",
            description=(
                "记笔记:一段纯文本,第一行会被当作标题。不传 note_id 是新建,传了是更新。"
                "适合「记一下」「别忘了」这类要长期留着的小事。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "完整内容(第一行是标题)"},
                    "note_id": {"type": "string", "description": "要更新的笔记 id(可空)"},
                },
                "required": ["content"],
            },
            fn=memory_note_write,
            owner="memory",
            needs_context=True,
            enabled=True,
            read_only=False,
            concurrency_safe=False,
        ),
        ToolSpec(
            name="memory_note_read",
            description="读一条笔记的完整内容。",
            parameters={
                "type": "object",
                "properties": {
                    "note_id": {"type": "string"},
                    "include_time": common_time,
                },
                "required": ["note_id"],
            },
            fn=memory_note_read,
            owner="memory",
            needs_context=True,
            enabled=True,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolSpec(
            name="memory_note_search",
            description="搜笔记(按内容子串;不传 query = 最近更新的几条)。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "关键词(可空)"},
                    "limit": {"type": "integer", "description": "最多几条(默认 10)"},
                    "include_time": common_time,
                },
            },
            fn=memory_note_search,
            owner="memory",
            needs_context=True,
            enabled=True,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolSpec(
            name="memory_note_delete",
            description="删一条笔记。",
            parameters={
                "type": "object",
                "properties": {"note_id": {"type": "string"}},
                "required": ["note_id"],
            },
            fn=memory_note_delete,
            owner="memory",
            needs_context=True,
            enabled=True,
            read_only=False,
            concurrency_safe=False,
        ),
    ]


def main_face_tools() -> list[ToolSpec]:
    """主对话的记忆工具声明(人物卡 / 事实)。"""
    return [
        ToolSpec(
            name="memory_find_person",
            description=(
                "查人物卡:按名字或别名找已认识的人,返回 entity_id、重要度、槽位、印象、"
                "最近互动。写实体或改卡前先查。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "人名或昵称"},
                    "limit": {"type": "integer", "description": "最多返回几个(默认 5)"},
                },
                "required": ["name"],
            },
            fn=memory_find_person,
            owner="memory",
            needs_context=True,
            enabled=True,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolSpec(
            name="memory_update_impression",
            description=(
                f"改人物卡自由段「我的印象」(最多 {IMPRESSION_MAX_CHARS} 字)。"
                "写满必须重写压缩,不会自动截断。who 可给昵称或 entity_id(重名时用 id)。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "who": {"type": "string"},
                    "text": {"type": "string", "description": "新的印象全文"},
                },
                "required": ["who", "text"],
            },
            fn=memory_update_impression,
            owner="memory",
            needs_context=True,
            enabled=True,
            read_only=False,
            concurrency_safe=False,
        ),
        ToolSpec(
            name="memory_set_importance",
            description="改人物卡重要度(0~100)。who 可给昵称或 entity_id。",
            parameters={
                "type": "object",
                "properties": {
                    "who": {"type": "string"},
                    "value": {"type": "integer", "description": "0~100"},
                },
                "required": ["who", "value"],
            },
            fn=memory_set_importance,
            owner="memory",
            needs_context=True,
            enabled=True,
            read_only=False,
            concurrency_safe=False,
        ),
        ToolSpec(
            name="memory_update_fact",
            description=(
                "更正一条既有事实:旧行标 superseded,新行 active。只改事实,不新增事实;"
                "不确定就不要写。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "fact_id": {"type": "string"},
                    "predicate": {"type": "string"},
                    "object": {"type": "string"},
                    "confidence": {"type": "number"},
                    "evidence": {"type": "string"},
                    "valence": {"type": ["number", "null"]},
                },
                "required": ["fact_id"],
            },
            fn=memory_update_fact,
            owner="memory",
            needs_context=True,
            enabled=True,
            read_only=False,
            concurrency_safe=False,
        ),
    ]


__all__ = [
    "IMPRESSION_MAX_CHARS",
    "find_person",
    "main_face_tools",
    "memory_find_person",
    "memory_note_delete",
    "memory_note_read",
    "memory_note_search",
    "memory_note_write",
    "memory_set_importance",
    "memory_update_fact",
    "memory_update_impression",
    "notes_tools",
    "resolve_person",
    "set_importance",
    "update_impression",
]
