"""维护调用的工具面:事件抽取里模型能看到的**全部**工具。

为什么只有两个(`MEMORY.md` §9.1 / S10 §4.21):

- `memory_find_person`:写实体前先查重、对齐已有的人,减少裂卡;
- `memory_write_events`:把事件(顺带实体与事实)批量写进本次维护的缓冲。

它们**不进主对话工具面**:`ToolSpec.enabled=False`,模型在主对话里永远看不到。
维护调用时由 `ToolContext.allowed_tools` 显式放行,`ToolRegistry.execute`
也只在这个白名单里允许执行(`core.tools.ToolContext` 的字段说明)。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from loguru import logger

from ...core.tools import ToolSpec
from .run import require

# 维护调用允许执行的工具名(白名单;与下面声明的工具一一对应)
MAINTENANCE_TOOL_NAMES: tuple[str, ...] = ("memory_find_person", "memory_write_events")

_EVENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "content": {"type": "string", "description": "完整事件(2~4 句,含对象/过程/结果/情绪)"},
        "brief": {"type": "string", "description": "一句话,注入与列表用"},
        "occurred_from": {"type": "string", "description": "事件开始时间(ISO8601)"},
        "occurred_to": {"type": "string", "description": "事件结束时间(ISO8601,可空)"},
        "importance": {"type": "number", "description": "0~1;≥0.8 视为重要,长期保留"},
        "mood": {"type": "string", "description": "情绪基调(七档预设或 ≤12 字自拟,可空)"},
        "participants": {"type": "array", "items": {"type": "string"}},
        "entities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "type": {
                        "type": "string",
                        "enum": ["person", "place", "thing", "org", "world"],
                    },
                    "aliases": {"type": "array", "items": {"type": "string"}},
                    "importance": {"type": "number"},
                },
                "required": ["name"],
            },
        },
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string"},
                    "predicate": {"type": "string"},
                    "object": {"type": "string"},
                    "object_kind": {"type": "string", "enum": ["literal", "entity"]},
                    "confidence": {"type": "number"},
                    "source": {"type": "string", "enum": ["stated", "inferred", "assumed"]},
                    "evidence": {"type": "string"},
                    "valence": {"type": ["number", "null"]},
                },
                "required": ["subject", "predicate", "object", "evidence"],
            },
        },
    },
    "required": ["content", "occurred_from"],
}


def memory_find_person(name: str, limit: int = 5) -> dict[str, Any]:
    """按名字或别名查已认识的人(维护工具)。

    返回 `entity_id` / 名字 / 重要度 / 别名:模型写实体前先看有没有同一个人。
    """
    run = require()
    entities = run.backend.find_entities_by_name(
        run.cid, name, types=("person",), limit=max(1, int(limit))
    )
    return {
        "entities": [
            {
                "entity_id": entity.entity_id,
                "name": entity.name,
                "importance": entity.importance,
                "aliases": list(entity.aliases),
            }
            for entity in entities
        ]
    }


def memory_write_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    """把一批事件写进本次维护的缓冲(维护工具)。

    只是缓冲:真正落库在 agent loop 完整结束后由主进程一个事务提交;
    中途失败整批丢弃。超过单次上限的条目会被丢弃并计数。
    """
    run = require()
    if not isinstance(events, list):
        raise ValueError("events 必须是数组")
    accepted = run.add_events([event for event in events if isinstance(event, dict)])
    return {
        "accepted": accepted,
        "buffered": len(run.buffer),
        "discarded": run.discarded,
    }


def maintenance_tools() -> list[ToolSpec]:
    """维护调用的工具声明(`memory.ai_tools` 的一部分;`enabled=False` 不进主对话)。"""
    return [
        ToolSpec(
            name="memory_find_person",
            description=(
                "按名字或别名查已认识的人,返回 entity_id、重要度、别名。"
                "写实体前先调用它查重,避免把同一个人写成两个。"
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
            enabled=False,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolSpec(
            name="memory_write_events",
            description=(
                "批量写入事件(可一次多条、可多次调用)。每条事件顺带给出实体与事实。"
                "本次维护只允许调用这个写工具与 memory_find_person,调用其它工具会被拒绝。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "events": {"type": "array", "items": _EVENT_SCHEMA},
                },
                "required": ["events"],
            },
            fn=memory_write_events,
            owner="memory",
            enabled=False,
            read_only=False,
            concurrency_safe=False,
        ),
    ]


__all__ = [
    "FORTNIGHTLY_TOOL_NAMES",
    "MAINTENANCE_TOOL_NAMES",
    "fortnightly_tools",
    "maintenance_tools",
    "memory_browse",
    "memory_find_person",
    "memory_open",
    "memory_search",
    "memory_write_events",
    "memory_write_fortnightly_journal",
]


# ------------------------------------------------------------------ 两周记专用工具集

# 两周记维护会话允许执行的工具名
FORTNIGHTLY_TOOL_NAMES: tuple[str, ...] = (
    "memory_browse",
    "memory_open",
    "memory_search",
    "memory_write_fortnightly_journal",
)


def _moment(value: object) -> datetime | None:
    """ISO8601 字符串（模型填的参数）→ aware datetime；空 / 坏值返回 None。"""
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        logger.warning(f"时间参数无法解析，忽略：{value!r}")
        return None


def memory_browse(
    time_from: str | None = None, time_to: str | None = None, limit: int = 20
) -> dict[str, Any]:
    """浏览窗口内的记忆条目（两周记的只读工具）。

    `time_from` / `time_to` 缺省就用本次窗口边界；只返回列表信息，正文用 memory_open。
    """
    run = require()
    entries = run.backend.fetch_entries(
        run.cid,
        since=_moment(time_from) or run.window_from,
        until=_moment(time_to) or run.window_to,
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


def memory_open(entry_id: str) -> dict[str, Any]:
    """打开一条记忆的完整正文（两周记的只读工具）。"""
    run = require()
    entry = run.backend.get_entry(run.cid, entry_id)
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


def memory_search(
    query: str,
    time_from: str | None = None,
    time_to: str | None = None,
    limit: int = 5,
    scope: str = "refined",
) -> dict[str, Any]:
    """检索记忆（两周记的只读工具；时间范围默认本窗口）。

    `scope="refined"` 查事件 / 两周记，`"raw"` 查原文块。维护会话里的检索**不算命中**，
    不写库、不重置时钟、不计晋升（契约 §4.3）。
    """
    from ..recall.retrieve import retrieve

    run = require()
    items = retrieve(
        run.backend,
        run.cid,
        query,
        scope=scope,
        limit=max(1, min(int(limit), 20)),
        since=_moment(time_from) or run.window_from,
        until=_moment(time_to) or run.window_to,
    )
    return {
        "results": [
            {
                "id": item.item_id,
                "kind": item.kind,
                "content": item.content,
                "occurred_from": item.occurred_from.isoformat(),
                "sim": item.sim,
            }
            for item in items
        ]
    }


def memory_write_fortnightly_journal(content: str) -> dict[str, Any]:
    """写出两周记正文（两周记会话里唯一的写工具，必须调用）。

    多次调用**完全覆盖**（最后一次是完整正文，不追加）；空正文算失败。
    """
    run = require()
    text = (content or "").strip()
    if not text:
        return {"ok": False, "error": "两周记正文为空，请给出完整正文"}
    run.write_journal(text)
    return {
        "ok": True,
        "chars": len(text),
        "calls": run.journal_calls,
        "note": "多次调用以最后一次为准",
    }


def fortnightly_tools() -> list[ToolSpec]:
    """两周记维护会话的工具声明（`enabled=False`，不进主对话）。"""
    return [
        ToolSpec(
            name="memory_browse",
            description="浏览本窗口内的记忆条目（时间倒序）。用 memory_open 看正文。",
            parameters={
                "type": "object",
                "properties": {
                    "time_from": {
                        "type": "string",
                        "description": "起始时间（ISO8601，缺省本窗口）",
                    },
                    "time_to": {"type": "string", "description": "结束时间（ISO8601，缺省本窗口）"},
                    "limit": {"type": "integer", "description": "最多几条（默认 20）"},
                },
            },
            fn=memory_browse,
            owner="memory",
            enabled=False,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolSpec(
            name="memory_open",
            description="打开一条记忆的完整正文与来源。",
            parameters={
                "type": "object",
                "properties": {
                    "entry_id": {"type": "string", "description": "memory_browse 给的 id"}
                },
                "required": ["entry_id"],
            },
            fn=memory_open,
            owner="memory",
            enabled=False,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolSpec(
            name="memory_search",
            description=(
                "检索记忆：refined 查事件与两周记，raw 查原文块。"
                "时间范围默认本窗口。本会话的检索不计命中。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "time_from": {
                        "type": "string",
                        "description": "起始时间（ISO8601，缺省本窗口）",
                    },
                    "time_to": {"type": "string", "description": "结束时间（ISO8601，缺省本窗口）"},
                    "limit": {"type": "integer", "description": "最多几条（默认 5）"},
                    "scope": {"type": "string", "enum": ["refined", "raw"]},
                },
                "required": ["query"],
            },
            fn=memory_search,
            owner="memory",
            enabled=False,
            read_only=True,
            concurrency_safe=True,
        ),
        ToolSpec(
            name="memory_write_fortnightly_journal",
            description=(
                "写出两周记正文。这是本次会话唯一的写工具，必须调用；"
                "多次调用以最后一次为准（完全覆盖），不要追加。"
            ),
            parameters={
                "type": "object",
                "properties": {"content": {"type": "string", "description": "完整的两周记正文"}},
                "required": ["content"],
            },
            fn=memory_write_fortnightly_journal,
            owner="memory",
            enabled=False,
            read_only=False,
            concurrency_safe=False,
        ),
    ]
