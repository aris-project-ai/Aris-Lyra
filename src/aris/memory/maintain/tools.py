"""维护调用的工具面:事件抽取里模型能看到的**全部**工具。

为什么只有两个(`MEMORY.md` §9.1 / S10 §4.21):

- `memory_find_person`:写实体前先查重、对齐已有的人,减少裂卡;
- `memory_write_events`:把事件(顺带实体与事实)批量写进本次维护的缓冲。

它们**不进主对话工具面**:`ToolSpec.enabled=False`,模型在主对话里永远看不到。
维护调用时由 `ToolContext.allowed_tools` 显式放行,`ToolRegistry.execute`
也只在这个白名单里允许执行(`core.tools.ToolContext` 的字段说明)。
"""

from __future__ import annotations

from typing import Any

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
    "MAINTENANCE_TOOL_NAMES",
    "maintenance_tools",
    "memory_find_person",
    "memory_write_events",
]
