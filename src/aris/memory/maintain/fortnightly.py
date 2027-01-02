"""两周记(fortnightly journal):轮末触发的独立维护会话。

契约:`MEMORY.md` §9.3,S10 §4.7。要点:

- **轮末、chat 串行队列内、同步跑**:回复落库后由 chat 的事件触发,下一条消息排队等它;
- **不建聊天会话**:不写 `chat_sessions`、不进历史页、不参与空闲轮换;上下文只在内存里,
  跑完即丢,只把正文落 `memory_entries(kind=fortnightly_journal)`;
- **窗口** = 最近一篇两周记之后到现在;触发要求窗口内**活跃天 ≥14**(真人消息)
  且至少有一条事件原料;
- **必须调用写工具**:没调用就提醒再来,`max_rounds` 内仍没写 = 失败,只 warning、不发报错文案;
- **多次调用 = 完全覆盖**,空正文 = 失败。

节流:轮末检查**每角色**在内存里 1 小时一次;失败后该角色进程内冷却 1 小时。
多角色各自独立,一个角色的节流 / 冷却不影响别人。
与随机回忆共用轮末窗口时两周记优先(随机回忆在 T15 落地时插到本入口之后)。
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from aris.service.behavior.loop import run as bus_behavior_loop_run
from aris.service.character import fortnightly_model as bus_character_fortnightly_model
from aris.service.character import model as bus_character_model
from aris.service.chat.history import HistoryMessage
from aris.service.chat.history import read as bus_chat_history_read
from aris.service.store import connect as bus_store_connect

from ...core.connection.llm.message import Message, MessageRole
from ...core.tools import ToolContext
from ..backends.base import EntryRow, MemoryBackend
from ..conf import get_memory_config
from ..library.registry import library_id_for, open_library
from ..scope import commit_backend
from .run import MaintenanceRun, activate
from .tools import FORTNIGHTLY_TOOL_NAMES

# 窗口内需要多少个「活跃天」才写两周记(不按自然两周)
ACTIVE_DAYS_REQUIRED = 14
# 轮末检查节流(秒):不是每轮都去查库
CHECK_THROTTLE_S = 3600.0
# 失败后的进程内冷却(秒)
FAIL_COOLDOWN_S = 3600.0
# 密集输入:5 分钟内真人消息超过这个数就本轮跳过
DENSE_WINDOW = timedelta(minutes=5)
DENSE_MAX_MESSAGES = 15
# 写工具没调用时最多提醒几次(每次是一整轮 agent loop)
MAX_ATTEMPTS = 2
# 不是「对方」的说话者(真人消息才算活跃)
_NON_HUMAN_SPEAKERS = ("aris", "system")
_KIND_FORTNIGHTLY = "fortnightly_journal"

# 节流 / 冷却按角色分键:多角色各有自己的窗口(缺省 = 从未检查,
# 不能用 0.0 当哨兵,monotonic 在刚开机时可能小于节流值)
_last_check: dict[str, float] = {}
_cooldown_until: dict[str, float] = {}


def reset_state() -> None:
    """清空节流 / 冷却状态(测试用)。"""
    _last_check.clear()
    _cooldown_until.clear()


def _throttled(cid: str, now_mono: float) -> bool:
    """该角色本轮是否跳过:1 小时检查节流 + 失败冷却,都按 cid 各算各的。"""
    last = _last_check.get(cid)
    if last is not None and now_mono - last < CHECK_THROTTLE_S:
        return True
    _last_check[cid] = now_mono
    if now_mono < _cooldown_until.get(cid, 0.0):
        logger.debug(f"两周记冷却中,本轮跳过(cid={cid})")
        return True
    return False


# ------------------------------------------------------------------ 判定


def _human_since(cid: str, since: datetime, until: datetime) -> list[HistoryMessage]:
    """经 `chat.history.read` 取 [since, until) 内的消息(分页读完)。

    活跃天与密集判定都用它:真人消息由 `speaker` 决定,不看正文里的段头文字。
    """
    if not bus_chat_history_read.bound:
        logger.debug("chat.history.read 不可用,两周记判定跳过")
        return []
    messages: list[HistoryMessage] = []
    cursor: tuple[datetime, str, int] | None = None
    while True:
        page = (
            bus_chat_history_read(
                cid,
                since=since,
                until=until,
                after=cursor,
                limit=500,
            )
            or {}
        )
        messages.extend(page.get("messages") or [])
        cursor = page.get("next")
        if not cursor:
            return messages


def _active_days(cid: str, since: datetime | None, until: datetime) -> int:
    """窗口内的活跃天数:当天至少一条真人消息(按进程本地时区切日)。"""
    start = since or (until - timedelta(days=ACTIVE_DAYS_REQUIRED))
    days = {
        message["occurred_at"].astimezone().date()
        for message in _human_since(cid, start, until)
        if str(message.get("speaker") or "") not in _NON_HUMAN_SPEAKERS
        and message.get("occurred_at") is not None
    }
    return len(days)


def _global_default_model() -> str | None:
    """providers.toml 的全局默认模型（memory 可 import core）。"""
    try:
        from ...core.connection.llm.config import load_providers
        from ...infra.settings import get_settings

        return load_providers(get_settings().llm_providers_file).default_model or None
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"读取全局默认模型失败：{exc}")
        return None


def _journal_model(cid: str) -> str | None:
    """两周记模型解析链:角色两周记模型 → 角色模型 → 全局两周记 → 全局默认。"""
    cfg = get_memory_config()
    candidates: list[str | None] = []
    if bus_character_fortnightly_model.bound:
        candidates.append(bus_character_fortnightly_model(cid))
    if bus_character_model.bound:
        candidates.append(bus_character_model(cid))
    candidates.extend([cfg.fortnightly.model or None, _global_default_model()])
    return next((ref for ref in candidates if ref), None)


def _is_dense(cid: str, now: datetime) -> bool:
    """最近 5 分钟内真人消息 > 15 条 = 密集,本轮跳过。"""
    recent = _human_since(cid, now - DENSE_WINDOW, now)
    humans = [
        message
        for message in recent
        if str(message.get("speaker") or "") not in _NON_HUMAN_SPEAKERS
    ]
    return len(humans) > DENSE_MAX_MESSAGES


def _anchor(backend: MemoryBackend, cid: str) -> EntryRow | None:
    """窗口起点:最近一篇两周记(直接查表,不建状态表)。"""
    entries = backend.fetch_entries(cid, kinds=(_KIND_FORTNIGHTLY,), limit=1)
    return entries[0] if entries else None


def _window_events(
    backend: MemoryBackend, cid: str, since: datetime | None, until: datetime
) -> list[EntryRow]:
    """窗口内的事件原料(判定与 source_ref 共用)。"""
    return backend.fetch_entries(cid, kinds=("event",), since=since, until=until)


# ------------------------------------------------------------------ 提示词


def _system_text() -> str:
    return (
        "你是 Aris,正在回顾过去两周发生的事情。"
        "用只读工具翻阅记忆,最后必须调用 memory_write_fortnightly_journal 写出两周记。"
    )


def _prompt_text(window_from: datetime | None, window_to: datetime, max_chars: int) -> str:
    start = window_from.isoformat() if window_from else "更早"
    return f"""回顾窗口:{start} ~ {window_to.isoformat()}

请写一篇两周记:把这段时间的经历收成一段连贯的叙述。

规则:
- 先可用只读工具翻阅:memory_browse / memory_open 看条目,memory_search 检索
  (时间范围默认本窗口;refined 查事件与两周记,raw 查原文块);
- 两周记写给人看,可以叙事,用名字与具体的事,不写「用户 / 对方」这种笼统称呼;
- 最后必须调用 memory_write_fortnightly_journal 给出完整正文;
- 多次调用以最后一次为准(完全覆盖,不要追加);正文不超过 {max_chars} 字;
- 没有值得写的内容就写「这段时间没有特别的事」,但写工具仍要调用。"""


# ------------------------------------------------------------------ 主流程


def maybe_run(
    cid: str,
    *,
    model_id: str,
    now: datetime | None = None,
    runner: Any = None,
) -> str | None:
    """轮末检查并在条件满足时跑一次两周记;返回写下的正文(跳过返回 None)。

    `runner` 默认经总线 `loop.run`;测试可注入(签名与 `AgentLoop.iter_events` 一致)。
    任何失败只记 warning,不影响对话。
    """
    moment = now or datetime.now(UTC)
    cfg = get_memory_config()
    if not cfg.fortnightly.enabled:
        return None
    if not cid or not model_id:
        return None
    if _throttled(cid, time.monotonic()):
        return None
    library_id = library_id_for(cid)
    if not library_id:
        logger.debug(f"角色 {cid} 未绑定记忆库,两周记跳过")
        return None

    with bus_store_connect() as conn, open_library(library_id, conn=conn) as backend:
        if backend is None:
            return None
        anchor = _anchor(backend, cid)
        window_from = anchor.occurred_from if anchor else None
        if window_from is not None and moment - window_from < timedelta(days=ACTIVE_DAYS_REQUIRED):
            return None  # 连 14 个日历天都没过,活跃天不可能够
        if _is_dense(cid, moment):
            logger.debug("最近 5 分钟输入密集,两周记下一轮再看")
            return None
        if _active_days(cid, window_from, moment) < ACTIVE_DAYS_REQUIRED:
            return None
        events = _window_events(backend, cid, window_from, moment)
        if not events:
            return None  # 无原料:跳过,不动锚点
        run = MaintenanceRun(
            cid=cid,
            backend=backend,
            window_from=window_from,
            window_to=moment,
        )
        try:
            with activate(run):
                _journal_loop(
                    run,
                    model_id=_journal_model(cid) or model_id,
                    runner=runner,
                    max_rounds=cfg.fortnightly.max_rounds,
                )
        except Exception as exc:  # noqa: BLE001 —— 两周记失败只 warning
            logger.warning(f"两周记维护调用失败:{type(exc).__name__}: {exc}")
            _cooldown_until[cid] = time.monotonic() + FAIL_COOLDOWN_S
            return None
        if not run.journal_text:
            logger.warning("两周记结束仍没有调用写工具,本次不写")
            _cooldown_until[cid] = time.monotonic() + FAIL_COOLDOWN_S
            return None
        text = run.journal_text
        max_chars = cfg.fortnightly.max_chars
        if len(text) > max_chars:
            logger.warning(f"两周记超长({len(text)} > {max_chars}),截断保存")
            text = text[:max_chars]
        source_ref = {
            "window_from": window_from.isoformat() if window_from else None,
            "window_to": moment.isoformat(),
            "entry_ids": [event.entry_id for event in events],
        }
        _commit(conn, backend, cid, text, source_ref, moment)
        logger.success(f"两周记已写入:{len(text)} 字(cid={cid})")
        return text


def _journal_loop(run: MaintenanceRun, *, model_id: str, runner: Any, max_rounds: int) -> None:
    """跑维护循环;没调用写工具就提醒再来(最多 MAX_ATTEMPTS 次)。"""
    messages = [
        Message(role=MessageRole.SYSTEM, content=_system_text()),
        Message(
            role=MessageRole.USER,
            content=_prompt_text(
                run.window_from,
                run.window_to or datetime.now(UTC),
                get_memory_config().fortnightly.max_chars,
            ),
        ),
    ]
    for attempt in range(MAX_ATTEMPTS):
        stream = (
            runner(messages, **_loop_kwargs(run, model_id, max_rounds))
            if runner
            else bus_behavior_loop_run(messages, **_loop_kwargs(run, model_id, max_rounds))
        )
        final = ""
        for event in stream:
            if str(getattr(event, "type", "")) == "done":
                final = getattr(event, "content", "") or ""
        if run.journal_text:
            return
        # 「读了但没写」:把模型最后的文本续上,再要求它调用写工具
        messages.append(Message(role=MessageRole.ASSISTANT, content=final))
        messages.append(
            Message(
                role=MessageRole.USER,
                content=(
                    "你还没有调用 memory_write_fortnightly_journal。"
                    "请现在调用它,给出完整正文(不要只说要做)。"
                ),
            )
        )
        logger.info(f"两周记第 {attempt + 1} 次没有写工具调用,提醒模型再来")


def _loop_kwargs(run: MaintenanceRun, model_id: str, max_rounds: int) -> dict[str, Any]:
    return {
        "model_id": model_id,
        "tools_enabled": True,
        "maintenance": True,
        "max_rounds": max_rounds,
        "tool_context": ToolContext(cid=run.cid, allowed_tools=FORTNIGHTLY_TOOL_NAMES),
    }


def _commit(
    conn: Any,
    backend: MemoryBackend,
    cid: str,
    text: str,
    source_ref: dict[str, Any],
    moment: datetime,
) -> None:
    """一个事务写两周记正文(不建会话行)。"""
    entry = EntryRow(
        entry_id="",
        cid=cid,
        preset="mid",  # 两周记不参与 w_eff 排序,preset 只是 NOT NULL 填充
        kind=_KIND_FORTNIGHTLY,
        content=text,
        occurred_from=moment,
        occurred_from_off=0,
        last_reinforced_at=moment,
        source_ref=source_ref,
        schema_version="fortnightly-v1",
    )
    if backend.backend == "lite":
        backend.insert_entries([entry])
        commit_backend(backend)
        return
    with conn.transaction():
        backend.insert_entries([entry])


# ------------------------------------------------------------------ 轮末入口


def on_turn_finished(cid: str | None, model_id: str, session_id: str) -> None:
    """订阅 `chat.turn_finished`:回复已落库后做一次两周记检查。

    事件订阅者异常会被总线隔离,这里再兜一层:两周记绝不能影响对话。
    """
    role = cid or ""
    journal = None
    try:
        journal = maybe_run(role, model_id=model_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"两周记轮末检查失败:{type(exc).__name__}: {exc}")
    if journal:
        return  # 两周记优先,随机回忆让位
    try:
        from ..recall.spontaneous import maybe_recall

        maybe_recall(role)
    except Exception as exc:  # noqa: BLE001 —— 随机回忆失败不影响对话
        logger.warning(f"随机回忆失败:{type(exc).__name__}: {exc}")


__all__ = [
    "ACTIVE_DAYS_REQUIRED",
    "CHECK_THROTTLE_S",
    "DENSE_MAX_MESSAGES",
    "DENSE_WINDOW",
    "FAIL_COOLDOWN_S",
    "maybe_run",
    "on_turn_finished",
    "reset_state",
]
