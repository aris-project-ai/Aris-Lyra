"""事件抽取:一次维护调用(标准 AgentLoop),抽出事件 / 实体 / 事实并一个事务落库。

契约:`MEMORY.md` §8 / §9.1 / §9.5,S10 §4.21。要点:

- **输入 = 当前 history 去掉尾部 N 条**(就是本次 compact 要吞掉的那段);
  N 由调用方(compact)决定并保证抽取与摘要用**同一段**。不从 DB 回读原文。
- **走标准 AgentLoop,不是 one-shot**:`tool_calls` 后必须回传 `tool` 结果。
- **工具面只有两件**:`memory_find_person` / `memory_write_events`(见 `tools.py`);
  本轮用 `ToolContext.allowed_tools` 收窄,其它工具调用被拒绝且不执行。
- **请求里的工具定义不动**:不卸载、不增删 `definitions()`,缓存前缀保持稳定;
  「卸载 / 装载」只是提示词里的通知,真正的限制在执行侧。
- **缓冲在循环完整结束后一个事务提交**;中途失败整批丢弃。
- **重试幂等**:`extract_key = hash(cid, 首条 ref, 末条 ref)`;重跑先删同 key 的
  抽取产物(事实只删 `updated_by='extraction'` 的)再写新的一批。
- **大窗口保护**:单次事件条数上限默认 60,超出丢弃并记日志。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from aris.service.behavior.loop import run as bus_behavior_loop_run
from aris.service.store import connect as bus_store_connect

from ...core.connection.llm.message import Message, MessageRole
from ...core.tools import ToolContext
from ..backends.base import EntityRow, EntryRow, MemoryBackend
from ..conf import get_memory_config
from ..decay import FACT_DECAY, PRESETS, Preset
from ..facts import entities as entity_graph
from ..facts import writer
from ..facts.predicates import UnknownPredicate
from ..facts.predicates import validate as validate_predicate
from ..library.registry import open_library
from ..timeutil import parse_iso
from .run import MaintenanceRun, activate
from .tools import MAINTENANCE_TOOL_NAMES

# 抽取产物的内容版本(提示词 / 模型换代时 +1,与库结构版本无关)
SCHEMA_VERSION = "extract-v1"
# loop 事件里「工具执行完成」的类型值(不 import behavior,按 StrEnum 的值比较)
_TOOL_EVENT = "tool"
# 一次维护的实体类型(模型没声明时按人处理;地点等靠声明)
_ENTITY_TYPES = ("person", "place", "thing", "org", "world")
# 单条注入文本的字段上限(mood 是短词)
_MOOD_MAX_CHARS = 12
# 模型没调用写工具时的重问次数(与两周记一致):第一次失败后提醒再来一次
MAX_ATTEMPTS = 2
_REMINDER = (
    "你还没有调用 memory_write_events。请现在调用它，把这段对话里值得记住的事件写进去"
    "（可以一次多条）；没有值得记的事就写一条最接近的，不要只回复文字。"
)


def _write_chunks(backend: MemoryBackend, cid: str, segments: Sequence[ExtractSegment]) -> None:
    """原文块与事件同事务写入；块失败不拖垮已抽取的事件（记 warning）。"""
    from ..chunks import write_chunks

    try:
        write_chunks(backend, cid, segments)
    except Exception as exc:  # noqa: BLE001 —— 原文档案是派生数据,失败不整轮回滚
        logger.warning(f"语义块写入失败(cid={cid}):{type(exc).__name__}: {exc}")


class MemoryUnavailable(RuntimeError):
    """记忆库不存在 / 未初始化(调用方决定降级还是失败)。"""


@dataclass(frozen=True)
class ExtractSegment:
    """抽取输入的一条消息(纯数据,不依赖 chat 的类型)。

    字段来自 `chat.history.read` 的形状:`ref` 是稳定 id(`<session_id>:<seq>`),
    用来算 `extract_key`;`occurred_at` 用来给缺时间的产物兜底。
    """

    role: str
    content: str
    ref: str
    occurred_at: datetime | None = None
    session_id: str | None = None


@dataclass
class ExtractResult:
    """一次抽取的结果统计(供 compact / 日志 / 测试使用)。"""

    key: str = ""
    events: int = 0
    entities: int = 0
    facts: int = 0
    superseded: int = 0
    discarded: int = 0
    tool_calls: int = 0
    rounds: int = 0
    wrote: bool = False


# ------------------------------------------------------------------ 输入与 key


def normalize_messages(
    messages: Sequence[ExtractSegment | dict[str, Any]],
) -> list[ExtractSegment]:
    """把 dict(chat.history.read 的形状)或 `ExtractSegment` 统一成段列表。

    `role` 缺失时用 `kind`(chat 的消息列叫 kind);两者都没有的条目跳过。
    """
    segments: list[ExtractSegment] = []
    for raw in messages:
        if isinstance(raw, ExtractSegment):
            segments.append(raw)
            continue
        role = str(raw.get("role") or raw.get("kind") or "").strip()
        if not role:
            continue
        content = raw.get("content")
        occurred = raw.get("occurred_at")
        if occurred is not None and not isinstance(occurred, datetime):
            occurred = parse_iso(str(occurred))
        ref = str(raw.get("ref") or "")
        if not ref:
            # 没有稳定 id 就没法算 extract_key;用序号兜底并记一次日志
            ref = f"#{len(segments)}"
        segments.append(
            ExtractSegment(
                role=role,
                content="" if content is None else str(content),
                ref=ref,
                occurred_at=occurred,
                session_id=raw.get("session_id"),
            )
        )
    return segments


def segment_key(cid: str, segments: Sequence[ExtractSegment]) -> str:
    """确定性 `extract_key` = hash(cid, 区间首条 message_id, 末条 message_id)。"""
    if not segments:
        return ""
    first = segments[0].ref
    last = segments[-1].ref
    digest = hashlib.sha256(f"{cid}\x00{first}\x00{last}".encode()).hexdigest()
    return digest[:32]


# ------------------------------------------------------------------ 提示词


_NOTICE = """[工具变更]
本轮开始前,你原有的全部工具都已被卸载。
现在只开放下面两个工具,调用其它任何工具都会被拒绝、不会执行:
- memory_find_person(name, limit=5):按名字或别名查已认识的人,返回 entity_id、重要度、别名。
- memory_write_events(events):批量写入事件,一次可以写多条,也可以多次调用。"""


def _instruction(max_events: int) -> str:
    return f"""[任务]
你是记忆整理助手。从下面的对话里抽取「有意义的行动单元」(事件),并顺带给出涉及的实体与稳定事实。

写法:
- 一次性把本次要记的事件放进 memory_write_events 的 events 数组;多件事就多条,不允许一条顶一段。
- 只写对话里出现过的内容,不编造、不写建议、不写"以下是摘要"这类元话语。
- 最多 {max_events} 条事件;超出会被丢弃,所以优先保留重要的事件。

每条事件的要素校验(防偷懒):
1. 必须含具体对象或话题;
2. 必须有结果或结论(日常状态类事实也算);
3. 禁止占位句式(如"做了一件事");
4. 可数:多件事多条。

events[] 每条字段:
- content:完整事件(2~4 句,含对象/话题/过程/结果/情绪)
- brief:一句话(注入与列表用)
- occurred_from / occurred_to:ISO8601 时间(取自对话里的时间)
- importance:0~1(≥0.8 视为重要,会长期保留)
- mood:可选;七档之一 happy/calm/warm/tired/down/annoyed/awkward,或 ≤12 字自拟
- participants:涉及的人名列表
- entities:[{{name, type: person|place|thing|org|world, aliases: [...], importance: 0~1}}]
- facts:[{{subject, predicate, object, object_kind: literal|entity, confidence: 0~1,
  source: stated|inferred|assumed, evidence: 原话片段, valence: -1~1|null}}]
  - predicate 只能是:name, called_as, birthday, lives_in, works_at(单值);
    likes, dislikes, knows, promised, feels_about(多值)
  - 每条 fact 必须带 evidence(原话片段),抽不出原话就不写这条
  - 只抽稳定的、会持续成立的信息;一次性的喜好与当下的情绪交给事件"""


def build_prompt(
    segments: Sequence[ExtractSegment],
    *,
    previous_summary: str | None = None,
    max_events: int = 60,
) -> list[Message]:
    """组装抽取请求:对话原文 + 末尾一段维护指令。

    对话里的 compact 摘要抽出来放进 `<之前的摘要>` 围栏(只作前情,不重复抽取);
    `previous_summary` 显式给出时优先用它。
    """
    summary_parts: list[str] = []
    if previous_summary:
        summary_parts.append(previous_summary)
    dialogue: list[str] = []
    roles = {"user": MessageRole.USER, "assistant": MessageRole.ASSISTANT}
    for segment in segments:
        if segment.role == "compact":
            summary_parts.append(segment.content)
            continue
        if segment.role == "system":
            continue  # 系统提示不参与抽取
        role = roles.get(segment.role, MessageRole.USER)
        dialogue.append(f"{'对方' if role is MessageRole.USER else 'Aris'}:{segment.content}")

    parts = [_NOTICE, "", _instruction(max_events)]
    if summary_parts:
        parts += [
            "",
            "<之前的摘要>",
            "这是你之前的摘要,只作前情,不要重复抽取。",
            "\n".join(summary_parts),
            "</之前的摘要>",
        ]
    parts += ["", "<之后的对话>", "\n".join(dialogue), "</之后的对话>"]
    return [Message(role=MessageRole.USER, content="\n".join(parts))]


# ------------------------------------------------------------------ 落库


def _clamp(value: Any, low: float, high: float) -> float:
    try:
        number = float(value)
    except TypeError, ValueError:
        return low
    return max(low, min(high, number))


def _entity_declarations(event: dict[str, Any]) -> list[dict[str, Any]]:
    """事件里的实体声明 + participants(没有声明的按人名补)。"""
    declared = [item for item in event.get("entities") or [] if isinstance(item, dict)]
    known = {str(item.get("name", "")).strip().lower() for item in declared}
    for name in event.get("participants") or []:
        clean = str(name).strip()
        if clean and clean.lower() not in known:
            declared.append({"name": clean})
            known.add(clean.lower())
    return [item for item in declared if str(item.get("name", "")).strip()]


def _resolve_entity(
    backend: MemoryBackend,
    cid: str,
    name: str,
    *,
    entity_type: str = "person",
    aliases: Sequence[str] = (),
    importance: float | None = None,
    seen_at: datetime,
) -> tuple[str, bool]:
    """消歧后取实体 id,没匹配上就新建;返回 `(entity_id, 是否新建)`。

    `MEMORY.md` §5.3 四段:候选(blocking)→ 判定(决策模型或地板+偏移)→ 合并。
    同名的多个候选若都判为同一实体,一并合并进第一个。
    """
    kind = entity_type if entity_type in _ENTITY_TYPES else "person"
    candidates = entity_graph.find_candidates(backend, cid, name, entity_type=kind)
    matches = [
        candidate.entity
        for candidate in candidates
        if entity_graph.same_entity(name, candidate.entity.name, similarity=candidate.similarity)
    ]
    if matches:
        canonical = matches[0]
        others = [entity.entity_id for entity in matches[1:]]
        if others:
            entity_graph.merge_entities(backend, cid, canonical.entity_id, others, now=seen_at)
            canonical = backend.get_entity(cid, canonical.entity_id) or canonical
        if canonical.name != name and name not in canonical.aliases:
            # 新叫法并进别名:下次靠 aliases 就能匹配上(lite 尤其只靠它)
            backend.upsert_entity(
                replace(canonical, aliases=[*canonical.aliases, name], last_seen=seen_at)
            )
        return canonical.entity_id, False
    score = 30 if importance is None else round(_clamp(importance, 0.0, 1.0) * 100)
    entity_id = backend.upsert_entity(
        EntityRow(
            entity_id="",
            cid=cid,
            type=kind,
            name=name,
            aliases=[str(alias) for alias in aliases if str(alias).strip()],
            importance=score,
            importance_source="model" if importance is not None else "default",
            first_seen=seen_at,
            last_seen=seen_at,
        )
    )
    return entity_id, True


def _write_event(
    backend: MemoryBackend,
    cid: str,
    key: str,
    event: dict[str, Any],
    *,
    important_threshold: float,
    fallback: datetime,
) -> tuple[int, int, int, int]:
    """写一条事件(含实体、关联、事实);返回(事件, 新实体, 事实, 被覆盖事实)。"""
    content = str(event.get("content") or "").strip()
    if not content:
        logger.warning("抽取事件缺 content,丢弃")
        return (0, 0, 0, 0)
    occurred_from = parse_iso(event.get("occurred_from"), fallback) or fallback
    occurred_to = parse_iso(event.get("occurred_to")) if event.get("occurred_to") else None
    importance = _clamp(event.get("importance"), 0.0, 1.0)
    preset = Preset.CORE if importance >= important_threshold else Preset.MID
    brief = str(event.get("brief") or "").strip()
    mood = str(event.get("mood") or "").strip() or None
    if mood and len(mood) > _MOOD_MAX_CHARS:
        logger.warning(f"mood 超长({len(mood)} 字),截到 {_MOOD_MAX_CHARS} 字:{mood!r}")
        mood = mood[:_MOOD_MAX_CHARS]

    # 实体先解析:事实与关联都要 entity_id
    entity_ids: dict[str, str] = {}
    entity_kinds: dict[str, str] = {}
    created_entities = 0

    def _entity(name: str, declaration: dict[str, Any] | None = None) -> str | None:
        nonlocal created_entities
        clean = name.strip()
        if not clean:
            return None
        if clean in entity_ids:
            return entity_ids[clean]
        declaration = declaration or {}
        kind = str(declaration.get("type") or "person")
        entity_id, created = _resolve_entity(
            backend,
            cid,
            clean,
            entity_type=kind,
            aliases=declaration.get("aliases") or (),
            importance=declaration.get("importance"),
            seen_at=occurred_from,
        )
        entity_ids[clean] = entity_id
        entity_kinds[clean] = kind
        if created:
            created_entities += 1
        return entity_id

    for declaration in _entity_declarations(event):
        _entity(str(declaration["name"]), declaration)

    entry_id = backend.insert_entries(
        [
            EntryRow(
                entry_id="",
                cid=cid,
                preset=preset,
                kind="event",
                content=content,
                brief=brief or None,
                mood=mood,
                importance=importance,
                occurred_from=occurred_from,
                occurred_to=occurred_to,
                occurred_from_off=_offset(occurred_from),
                occurred_to_off=_offset(occurred_to) if occurred_to else None,
                weight=PRESETS[preset].weight,
                last_reinforced_at=occurred_from,
                session_id=event.get("_session_id"),
                source_ref={"extract_key": key},
                schema_version=SCHEMA_VERSION,
            )
        ]
    )[0]

    links: set[tuple[str, str]] = set()
    fact_rows = 0
    superseded = 0
    for fact in event.get("facts") or []:
        if not isinstance(fact, dict):
            continue
        evidence = str(fact.get("evidence") or "").strip()
        if not evidence:
            logger.warning("事实缺 evidence(原话片段),丢弃")
            continue
        try:
            predicate = validate_predicate(str(fact.get("predicate") or ""))
        except UnknownPredicate as exc:
            logger.warning(f"丢弃一条事实:{exc}")
            continue
        subject_id = _entity(str(fact.get("subject") or ""))
        if subject_id is None:
            logger.warning("事实缺主体,丢弃")
            continue
        object_kind = str(fact.get("object_kind") or "literal")
        object_entity_id = None
        object_literal = None
        if object_kind == "entity":
            object_entity_id = _entity(str(fact.get("object") or ""))
            if object_entity_id is None:
                object_literal = str(fact.get("object") or "")
        else:
            object_literal = str(fact.get("object") or "")
        if object_entity_id is None and not object_literal:
            logger.warning("事实缺对象,丢弃")
            continue
        source_kind = str(fact.get("source") or "stated")
        if source_kind not in FACT_DECAY:
            source_kind = "stated"
        _, confirmed = writer.write_fact(
            backend,
            cid,
            subject_id=subject_id,
            predicate=predicate,
            object_entity_id=object_entity_id,
            object_literal=object_literal,
            confidence=_clamp(fact.get("confidence"), 0.0, 1.0),
            source_kind=source_kind,
            evidence=evidence,
            source_event_id=entry_id,
            valid_from=occurred_from,
            valence=(
                _clamp(fact.get("valence"), -1.0, 1.0) if fact.get("valence") is not None else None
            ),
        )
        fact_rows += 0 if confirmed else 1
        links.add((subject_id, "subject"))
        if object_entity_id:
            links.add((object_entity_id, "object"))
    for name, entity_id in entity_ids.items():
        kind = entity_kinds.get(name, "person")
        links.add((entity_id, "place" if kind == "place" else "subject"))
    backend.link_event_entities(entry_id, sorted(links))
    return (1, created_entities, fact_rows, superseded)


def _offset(moment: datetime | None) -> int | None:
    """aware 时间的 UTC 偏移(秒);naive 返回 None。"""
    if moment is None or moment.tzinfo is None:
        return None
    offset = moment.utcoffset()
    return int(offset.total_seconds()) if offset is not None else None


def _write_all(
    backend: MemoryBackend,
    run: MaintenanceRun,
    key: str,
    *,
    important_threshold: float,
    fallback: datetime,
) -> ExtractResult:
    """先清同 key 旧产物,再写本次缓冲(调用方负责事务)。"""
    result = ExtractResult(key=key, discarded=run.discarded)
    backend.purge_extraction(run.cid, key)
    for event in run.buffer:
        events, entities, facts, superseded = _write_event(
            backend,
            run.cid,
            key,
            event,
            important_threshold=important_threshold,
            fallback=fallback,
        )
        result.events += events
        result.entities += entities
        result.facts += facts
        result.superseded += superseded
    result.wrote = result.events > 0
    return result


# ------------------------------------------------------------------ 主入口


Runner = Callable[..., Iterable[Any]]


def extract_events(
    cid: str,
    library_id: str,
    messages: Sequence[ExtractSegment | dict[str, Any]],
    *,
    model_id: str,
    previous_summary: str | None = None,
    runner: Runner | None = None,
    max_rounds: int | None = None,
    max_events: int | None = None,
    now: datetime | None = None,
) -> ExtractResult:
    """跑一次事件抽取并落库(维护调用;详见模块 docstring)。

    `messages` 由调用方去掉尾部 N 条(与随后的 compact 摘要用同一段)。
    `runner` 默认经总线 `loop.run`;测试可注入(签名与 `AgentLoop.iter_events` 一致)。
    """
    segments = normalize_messages(messages)
    if not segments:
        return ExtractResult()
    cfg = get_memory_config()
    rounds = cfg.extract.max_rounds if max_rounds is None else max_rounds
    cap = cfg.extract.max_events if max_events is None else max_events
    key = segment_key(cid, segments)
    prompt = build_prompt(segments, previous_summary=previous_summary, max_events=cap)
    fallback = next((s.occurred_at for s in segments if s.occurred_at), now or datetime.now(UTC))
    session_id = next((s.session_id for s in reversed(segments) if s.session_id), None)
    call_kwargs: dict[str, Any] = {
        "model_id": model_id,
        "max_rounds": rounds,
        "tools_enabled": True,
        "maintenance": True,
        "tool_context": ToolContext(cid=cid, allowed_tools=MAINTENANCE_TOOL_NAMES),
    }

    with bus_store_connect() as conn, open_library(library_id, conn=conn) as backend:
        if backend is None:
            raise MemoryUnavailable(f"记忆库 {library_id} 不存在或未初始化")
        run = MaintenanceRun(cid=cid, backend=backend, max_events=cap, session_id=session_id)
        tool_calls = 0
        work = list(prompt)
        for attempt in range(MAX_ATTEMPTS):
            final = ""
            with activate(run):
                stream = (
                    runner(work, **call_kwargs)
                    if runner
                    else bus_behavior_loop_run(work, **call_kwargs)
                )
                for event in stream:
                    kind = str(getattr(event, "type", ""))
                    if kind == _TOOL_EVENT:
                        tool_calls += 1
                    elif kind == "done":
                        final = str(getattr(event, "content", "") or "")
            if run.buffer or attempt + 1 >= MAX_ATTEMPTS:
                break
            # 「读了但没写」:把最后的回答续上,再明确要求调用写工具
            work.append(Message(role=MessageRole.ASSISTANT, content=final))
            work.append(Message(role=MessageRole.USER, content=_REMINDER))
            logger.info(f"事件抽取第 {attempt + 1} 次没有调用写工具,提醒模型再来(cid={cid})")
        if not run.buffer:
            logger.warning(f"事件抽取没有产生任何写入(cid={cid},key={key})")
            return ExtractResult(key=key, discarded=run.discarded, tool_calls=tool_calls)
        for event in run.buffer:
            event.setdefault("_session_id", session_id)
        if backend.backend == "lite":
            sqlite_conn = backend._conn  # lite 连接归后端自持
            try:
                result = _write_all(
                    backend,
                    run,
                    key,
                    important_threshold=cfg.weight.important_threshold,
                    fallback=fallback,
                )
                _write_chunks(backend, cid, segments)
                sqlite_conn.commit()
            except Exception:
                sqlite_conn.rollback()
                raise
        else:
            with conn.transaction():
                result = _write_all(
                    backend,
                    run,
                    key,
                    important_threshold=cfg.weight.important_threshold,
                    fallback=fallback,
                )
                _write_chunks(backend, cid, segments)
        result.tool_calls = tool_calls
        return result


def extract_service(
    cid: str,
    library_id: str,
    messages: Sequence[ExtractSegment | dict[str, Any]],
    *,
    model_id: str,
    previous_summary: str | None = None,
    max_rounds: int | None = None,
    max_events: int | None = None,
) -> dict[str, Any]:
    """总线服务 `memory.maintain.extract`:返回可序列化的结果(不暴露 dataclass)。"""
    result = extract_events(
        cid,
        library_id,
        messages,
        model_id=model_id,
        previous_summary=previous_summary,
        max_rounds=max_rounds,
        max_events=max_events,
    )
    return {
        "key": result.key,
        "events": result.events,
        "entities": result.entities,
        "facts": result.facts,
        "superseded": result.superseded,
        "discarded": result.discarded,
        "tool_calls": result.tool_calls,
        "wrote": result.wrote,
    }


__all__ = [
    "SCHEMA_VERSION",
    "ExtractResult",
    "ExtractSegment",
    "MemoryUnavailable",
    "build_prompt",
    "extract_events",
    "extract_service",
    "normalize_messages",
    "segment_key",
]
