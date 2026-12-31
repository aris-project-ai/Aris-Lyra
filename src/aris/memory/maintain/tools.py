"""维护调用的写工具:事件抽取与两周记各自唯一的写入口。

维护会话能看到的**全部**工具(读 + 写)由 `ToolContext.allowed_tools` 收窄:

- 事件抽取:`memory_find_person`(主对话面已声明)+ `memory_write_events`;
- 两周记:`memory_browse` / `memory_open` / `memory_search`(主对话面已声明)
  + `memory_write_fortnightly_journal`。

写工具**不进主对话工具面**:`ToolSpec.enabled=False`,模型在主对话里永远看不到。
工具注册表只按白名单放行执行(`core.tools.ToolContext` 的字段说明)。
"""

from __future__ import annotations

from typing import Any

from loguru import logger

from ...core.tools import ToolSpec
from .run import MaintenanceRun, require

# 事件抽取允许执行的工具名(含主对话面已声明的那件)
MAINTENANCE_TOOL_NAMES: tuple[str, ...] = ("memory_find_person", "memory_write_events")

# 两周记维护会话允许执行的工具名(读工具复用主对话面)
FORTNIGHTLY_TOOL_NAMES: tuple[str, ...] = (
    "memory_browse",
    "memory_open",
    "memory_search",
    "memory_write_fortnightly_journal",
)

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


# ------------------------------------------------------------------ 事件抽取


def memory_write_events(events: list[dict[str, Any]], _context: Any = None) -> dict[str, Any]:
    """把一批事件写进本次维护的缓冲(维护工具)。

    只是缓冲:真正落库在 agent loop 完整结束后由主进程一个事务提交;
    中途失败整批丢弃。超过单次上限的条目会被丢弃并计数。

    `_context` 由工具注册表注入:多角色并行维护时按 `cid` 找到本次运行。
    """
    run = require(getattr(_context, "cid", None))
    if not isinstance(events, list):
        raise ValueError("events 必须是数组")
    accepted = run.add_events([event for event in events if isinstance(event, dict)])
    return {
        "accepted": accepted,
        "buffered": len(run.buffer),
        "discarded": run.discarded,
    }


def maintenance_tools() -> list[ToolSpec]:
    """事件抽取专用的写工具声明(`enabled=False` 不进主对话)。"""
    return [
        ToolSpec(
            name="memory_write_events",
            description=(
                "批量写入事件(可一次多条、可多次调用)。每条事件顺带给出实体与事实。"
                "本次维护只允许调用这个写工具,调用其它写工具会被拒绝。"
            ),
            parameters={
                "type": "object",
                "properties": {"events": {"type": "array", "items": _EVENT_SCHEMA}},
                "required": ["events"],
            },
            fn=memory_write_events,
            owner="memory",
            enabled=False,
            read_only=False,
            concurrency_safe=False,
            needs_context=True,
        ),
    ]


# ------------------------------------------------------------------ 两周记


def memory_write_fortnightly_journal(content: str, _context: Any = None) -> dict[str, Any]:
    """写出两周记正文(两周记会话里唯一的写工具,必须调用)。

    多次调用**完全覆盖**(最后一次是完整正文,不追加);空正文算失败。
    `_context` 由工具注册表注入,按 cid 找到本次运行。
    """
    run: MaintenanceRun = require(getattr(_context, "cid", None))
    text = (content or "").strip()
    if not text:
        return {"ok": False, "error": "两周记正文为空,请给出完整正文"}
    run.write_journal(text)
    logger.debug(f"两周记写工具第 {run.journal_calls} 次调用({len(text)} 字)")
    return {
        "ok": True,
        "chars": len(text),
        "calls": run.journal_calls,
        "note": "多次调用以最后一次为准",
    }


def fortnightly_tools() -> list[ToolSpec]:
    """两周记专用的写工具声明(读工具复用主对话面)。"""
    return [
        ToolSpec(
            name="memory_write_fortnightly_journal",
            description=(
                "写出两周记正文。这是本次会话唯一的写工具,必须调用;"
                "多次调用以最后一次为准(完全覆盖),不要追加。"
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
            needs_context=True,
        ),
    ]


__all__ = [
    "FORTNIGHTLY_TOOL_NAMES",
    "MAINTENANCE_TOOL_NAMES",
    "fortnightly_tools",
    "maintenance_tools",
    "memory_write_events",
    "memory_write_fortnightly_journal",
]
