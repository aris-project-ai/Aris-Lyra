"""文字对话会话（aris tui）。

维护多轮对话历史（内存），流式调用 LLM，并把每轮问答作为日志落盘到
`<data_dir>/logs/YYYY-MM-DD/chat.log`，便于日后回溯与记忆系统接入。

M1 上收后会话**不自建**引擎 / 工具注册表 / 技能管理器 / agent loop，
而是注入 `BehaviorRuntime`（默认取 `behavior.runtime` 的进程级那一份）——
原来每开一段对话都自建并 provide 一次，单槽总线服务会被互相顶掉。
"""

from __future__ import annotations

import datetime
import json
import os
import select
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

from ..behavior import BehaviorRuntime, LoopEventType
from ..behavior.runtime import get_runtime
from ..core.connection.llm import LLMEngine, Message, MessageRole
from ..core.connection.llm.content import blocks_from_json
from ..core.connection.llm.errors import ContextOverflowError
from ..core.tools import ToolContext
from ..i18n import t
from ..service.types import JsonObject
from .commands import (
    ParsedCommand,
    parse_command,
)
from .compact import (
    SUMMARY_PREFIX,
    CompactFailed,
    SplitHistory,
    decide,
    fallback_ratios,
    split_history,
    summary_request,
)
from .compact_conf import get_compact_config
from .conf import get_chat_config
from .history import (
    PersistError,
    TurnRecord,
    load_context,
    naive_local,
    persist_buffered_user_rows,
    persist_turn,
    write_compact_row,
)
from .migrations import MESSAGES_TABLE, SESSIONS_TABLE
from .tui_commands import PROMPT_ARIS, PROMPT_USER, tui_command_help

if TYPE_CHECKING:
    from psycopg import Connection

    from ..core.inbound import InboundMessage
from aris.service.character import error_text as bus_character_error_text
from aris.service.character import model as bus_character_model
from aris.service.character import resolve as bus_character_resolve
from aris.service.character import set_model as bus_character_set_model
from aris.service.character import system_prompt as bus_character_system_prompt
from aris.service.character import thinking as bus_character_thinking
from aris.service.memory import fallback_context as bus_memory_fallback_context
from aris.service.memory import identity_tips as bus_memory_identity_tips
from aris.service.memory import inject_context as bus_memory_inject_context
from aris.service.memory import library_for as bus_memory_library_for
from aris.service.memory import pending_recall as bus_memory_pending_recall
from aris.service.memory.maintain import extract as bus_memory_maintain_extract
from aris.service.store import connect as bus_store_connect


def _resolve_cid(cid: str | None) -> str | None:
    """选定角色 cid：显式给的优先，否则问 character 模块要默认角色（未注册则 None）。"""
    if cid or not bus_character_resolve.bound:
        return cid
    return bus_character_resolve()


def _default_system_prompt(cid: str | None) -> str:
    """默认系统提示词：经总线取该角色的人设（`cid` 省略时取默认角色）。

    `character.system_prompt` 的 `cid` 必填（防静默串号），故先解析出 cid 再取；
    人设空就是空，不设兜底人设（角色设定完全归用户）。
    """
    if not bus_character_system_prompt.bound:
        return ""
    resolved = cid or bus_character_resolve()
    return bus_character_system_prompt(resolved)


_chat_config = get_chat_config()


# ---------- 会话状态机（§4.4：chat_sessions 行操作；store 不可用时降级内存） ----------


@dataclass(frozen=True)
class ActiveSession:
    """一行 active 会话（chat_sessions 的物化读取）。"""

    session_id: str
    cid: str
    started_at: datetime.datetime
    last_active: datetime.datetime


def _insert_active(conn: Connection[Any], cid: str, *, source: str) -> ActiveSession:
    """插入一行 active 会话（不提交；事务边界归调用方）。"""
    sources = json.dumps([{"platform": source}])
    row = conn.execute(
        "INSERT INTO " + SESSIONS_TABLE + " (cid, sources) VALUES (%s, %s::jsonb) "
        "RETURNING session_id::text, started_at, last_active",
        (cid, sources),
    ).fetchone()
    assert row is not None
    started_at = naive_local(row[1])
    last_active = naive_local(row[2])
    assert started_at is not None and last_active is not None
    return ActiveSession(session_id=row[0], cid=cid, started_at=started_at, last_active=last_active)


def ensure_active_session(cid: str | None, *, source: str = "tui") -> ActiveSession | None:
    """取当前 active 会话；无则补建（首建 info；回档 / 损坏导致的缺失记 error）。"""
    if cid is None:
        return None
    with bus_store_connect() as conn:
        row = conn.execute(
            "SELECT session_id::text, started_at, last_active FROM "
            + SESSIONS_TABLE
            + " WHERE cid = %s AND status = 'active'",
            (cid,),
        ).fetchone()
        if row is not None:
            started_at = naive_local(row[1])
            last_active = naive_local(row[2])
            assert started_at is not None and last_active is not None
            return ActiveSession(
                session_id=row[0],
                cid=cid,
                started_at=started_at,
                last_active=last_active,
            )
        existed = conn.execute(
            "SELECT 1 FROM " + SESSIONS_TABLE + " WHERE cid = %s LIMIT 1", (cid,)
        ).fetchone()
        if existed is not None:
            logger.error(f"cid={cid} 存在历史会话但没有 active 行（回档或损坏），自动新建 active")
        else:
            logger.info(f"cid={cid} 首个会话，创建 active 行")
        session = _insert_active(conn, cid, source=source)
        conn.commit()
        return session


def rotate_session(cid: str | None, *, source: str = "tui") -> ActiveSession | None:
    """轮换：一个事务内旧 active 置 closed + 插入新 active（空闲轮换与 /#new-s 共用）。"""
    if cid is None:
        return None
    with bus_store_connect() as conn, conn.transaction():
        conn.execute(
            "UPDATE " + SESSIONS_TABLE + " SET status = 'closed', last_active = now()"
            " WHERE cid = %s AND status = 'active'",
            (cid,),
        )
        return _insert_active(conn, cid, source=source)


def active_session_id(cid: str | None) -> str | None:
    """读当前 active 会话 id（session_stale 校验用）；PG 不可用返回 None。"""
    if cid is None or not bus_store_connect.bound:
        return None
    try:
        with bus_store_connect() as conn:
            row = conn.execute(
                "SELECT session_id::text FROM "
                + SESSIONS_TABLE
                + " WHERE cid = %s AND status = 'active'",
                (cid,),
            ).fetchone()
            return row[0] if row else None
    except Exception as exc:  # noqa: BLE001 —— 会话行不可用时按「无 active」处理
        logger.warning(f"读 active 会话失败（cid={cid}）：{type(exc).__name__}: {exc}")
        return None


# ---------- 时间感知（§4.4：只进请求副本，不写历史） ----------


_WEEKDAYS = "一二三四五六日"


def format_time_line(now: datetime.datetime, *, show_timezone: bool = False) -> str:
    """契约格式：[当前时间 2026-12-04 01:30 周四]，show_timezone 时附 UTC 偏移。"""
    aware = now.astimezone()  # naive → 本地时区（%z 才有值）
    line = f"[当前时间 {now:%Y-%m-%d %H:%M} 周{_WEEKDAYS[now.weekday()]}"
    if show_timezone:
        offset = aware.strftime("%z")
        line += f" UTC{offset[:3]}:{offset[3:]}"
    return line + "]"


class TimeAwareness:
    """「知道当前时间」的保鲜状态（三来源：get_current_time 返回 / time_gap 行 / 本注入）。"""

    def __init__(self, *, enabled: bool, refresh_minutes: int, show_timezone: bool) -> None:
        self.enabled = enabled
        self.refresh = datetime.timedelta(minutes=refresh_minutes)
        self.show_timezone = show_timezone
        self.last_known: datetime.datetime | None = None

    def mark_known(self, now: datetime.datetime) -> None:
        """任一来源「知道了时间」都刷新保鲜期。"""
        self.last_known = now

    def due(self, now: datetime.datetime) -> bool:
        """开启且超过刷新间隔（新会话 / 重启后 last_known 为 None → 首轮补一次）。"""
        if not self.enabled:
            return False
        return self.last_known is None or now - self.last_known >= self.refresh

    def reset(self) -> None:
        """新会话 / 重启后视为不知道时间。"""
        self.last_known = None


def format_source_header(
    *, platform: str, chat_label: str, chat_type: str, sender_label: str
) -> str:
    """段头（§4.4 2026-11-13 定）：群 `[Matrix 群 | 小明]`、私 `[Matrix 小明]`、前端 `[TUI]`。

    - 群聊用 `|` 分隔（有 `|` = 群里谁在说）；私聊不带 `|`；
    - 前端来源（TUI / WebUI）不写说话者（座前可能是普通用户）；
    - 不写内部 id（随机串破坏提示稳定性、吃不到 KV cache）。
    """
    frontend = {"tui", "webui"}
    if platform.lower() in frontend:
        return f"[{platform}] "
    # chat_label 可能已是别名（微信·小明），避免段头重复平台名
    prefix = f"{platform}·"
    if chat_label.startswith(prefix):
        chat_label = chat_label[len(prefix) :]
    if chat_type == "private" or not chat_label:
        # 私聊 / 群聊无名称：只写说话者（群名与说话者相同时不重复）
        who = sender_label or chat_label or "?"
        return f"[{platform} {who}] "
    return f"[{platform} {chat_label} | {sender_label or '?'}] "


def estimate_tokens(text: str) -> int:
    """粗估 token：CJK 约 1 字 / token，ASCII 约 4 字符 / token（不承诺对齐计费口径）。"""
    cjk = sum(1 for ch in text if ord(ch) > 0x2E7F)
    return cjk + (len(text) - cjk) // 4 + 1


@dataclass
class CommandResult:
    """指令执行结果：反馈文本 + UI 动作标记（退出 / 清屏）。"""

    text: str = ""
    quit: bool = False
    clear: bool = False


def _chat_log_path(log_dir: Path) -> Path:
    """取当日对话日志路径；文件超限时依次切新文件（.1 .2 ...）。"""
    base = log_dir / "chat.log"
    if base.exists() and base.stat().st_size >= _chat_config.log_rotation_bytes:
        index = 1
        while True:
            candidate = log_dir / f"chat.log.{index}"
            if not candidate.exists() or candidate.stat().st_size < _chat_config.log_rotation_bytes:
                return candidate
            index += 1
    return base


def _discard_pending_input() -> None:
    """丢弃终端里尚未被读取的已输入字符（typeahead）。

    Aris 流式回复期间用户可能提前输入了文字，这些字符会滞留在输入缓冲，
    若不清空会被当作下一轮的用户输入。仅对终端 stdin 有效。
    """
    if not sys.stdin.isatty():
        return
    while select.select([sys.stdin], [], [], 0)[0]:
        try:
            os.read(sys.stdin.fileno(), 65536)
        except BlockingIOError, OSError:
            break


class ChatSession:
    """一段多轮对话：内存保存历史，流式收发消息，对话内容落盘日志。

    每次 ask() 会把用户消息与 Aris 回复追加进内存历史，并把该轮问答
    写入当日对话日志文件。
    """

    def __init__(
        self,
        engine: LLMEngine | None = None,
        *,
        runtime: BehaviorRuntime | None = None,
        model_id: str | None = None,
        cid: str | None = None,
        system_prompt: str | None = None,
        data_dir: Path | None = None,
        thinking: str | None = None,  # 思考档位（None = 跟随角色 / 模型默认；§4.3.1）
        tools_enabled: bool = True,
    ) -> None:
        """建一段会话。

        ``runtime``/``engine`` 可省：默认取 `behavior.runtime` 的**进程级运行时**
        （M1 上收，见 `behavior/runtime.py`）。测试或需要
        独立运行时时显式传：给 ``engine`` 会用该引擎自建一份运行时（工具面按
        ``tools_enabled`` 决定），给 ``runtime`` 则直接复用。

        ``cid`` 是角色 id（M2）：缺省时按 `<data>/config/chat.toml` 的 ``character``、
        再退到 character 模块的默认角色；`system_prompt` 显式给了则不取人设。
        """
        if runtime is None:
            if engine is None:
                runtime = get_runtime()
            else:
                runtime = BehaviorRuntime(engine, with_tools=tools_enabled)
        elif engine is not None and engine is not runtime.engine:
            raise ValueError("engine 与 runtime 指向不同的 LLM 引擎，二者只能给一个")

        if data_dir is None:
            from ..infra.settings import get_settings

            data_dir = get_settings().data_dir
        if system_prompt is None:
            # 只在需要默认人设时才解析 / 播种角色（显式 --system 不碰角色目录）
            cid = _resolve_cid(cid or _chat_config.character)
            system_prompt = _default_system_prompt(cid)

        self.runtime = runtime
        self.cid = cid  # 角色 id（M2 起人设按 cid 取；M3 会话按 cid 分区）
        self.engine = runtime.engine
        self.registry = runtime.registry
        self.available_models = self.engine.providers.chat_models()
        self._default_model = self.engine.providers.default_model
        # 显式模型 > 角色绑定模型 > 全局默认(S10 §4.8)
        self.model_id = model_id or self._role_model() or self._default_model
        self.thinking = thinking  # 显式档位优先；None = 角色级 > 模型级兜底
        self.tools_enabled = tools_enabled
        # 系统提示词：人设（工具启用时再拼工具提示与技能菜单）；末尾固定一句记忆标记解释（§6.1）
        base_prompt = runtime.system_prompt(system_prompt) if tools_enabled else system_prompt
        self._system_prompt = base_prompt + "\n\n" + t("memory.inject_hint")
        self.history: list[Message] = [
            Message(role=MessageRole.SYSTEM, content=self._system_prompt)
        ]
        # 与 history 平行的时间戳（None = 无时间语义，如 system 行）；time_gap 判定用
        self._history_stamps: list[datetime.datetime | None] = [None]
        # 会话状态机（§4.4）：chat_sessions 行；store 不可用 → 内存模式（TUI 照常对话）
        self._session_pg_ok = bus_store_connect.bound
        self._session: ActiveSession | None = None
        if self._session_pg_ok:
            try:
                self._session = ensure_active_session(cid)
            except Exception as exc:  # noqa: BLE001 —— 会话行不可用退内存模式，不阻断对话
                self._session_pg_ok = False
                logger.warning(
                    f"会话行不可用，本轮内存模式对话（cid={cid}）：{type(exc).__name__}: {exc}"
                )
        # 时间感知（§4.4）：超过保鲜期才在请求副本里补时间
        self._awareness = TimeAwareness(
            enabled=_chat_config.time_awareness_enabled,
            refresh_minutes=_chat_config.time_awareness_refresh_minutes,
            show_timezone=_chat_config.time_awareness_show_timezone,
        )
        # 三层存储（§4.4）：内存上下文由 PG 组装；JSONL/PG 轮次双写（T8）
        self._next_seq = 1
        # 与 history 平行的 seq（compact 水位线与摘要行要用）
        self._history_seqs: list[int | None] = [None]
        # 最近一次提供方 usage（第一手）与它对应的 history 长度
        self._last_usage: dict[str, int] | None = None
        self._usage_at = 0
        if self._session_pg_ok and self._session is not None:
            try:
                self._load_context_from_pg()
            except Exception as exc:  # noqa: BLE001 —— 组装失败按新会话继续（不阻断对话）
                logger.warning(f"内存上下文组装失败，按新会话继续：{type(exc).__name__}: {exc}")
        # 降级恢复状态：降级后记住实际生效的模型，下一轮竞速回主模型
        log_dir = data_dir / "logs" / datetime.date.today().isoformat()
        log_dir.mkdir(parents=True, exist_ok=True)
        self._log_dir = log_dir

    def flush_external(self, messages: list[InboundMessage]) -> int:
        """决策环形缓冲命中冲刷：写进当前会话历史，返回写入条数（§4.4 / §8.9）。

        只随判「说」/ 触发命中调用，调用方保证在管线串行点执行；
        event_id 按当前会话去重，已在历史里的不重复写。
        """
        if not messages or not self._session_pg_ok or self._session is None:
            return 0
        from ..core.inbound import InboundMessage

        items = [m for m in messages if isinstance(m, InboundMessage) and m.text.strip()]
        if not items:
            return 0
        assert self.cid is not None
        session_id = self._session.session_id
        with bus_store_connect() as conn:
            known = {
                str(r[0])
                for r in conn.execute(
                    "SELECT source->>'event_id' FROM "
                    + MESSAGES_TABLE
                    + " WHERE session_id = %s AND source ? 'event_id'",
                    (session_id,),
                ).fetchall()
                if r[0]
            }
            fresh = [m for m in items if not m.event_id or m.event_id not in known]
            if not fresh:
                return 0
            rows: list[dict] = []
            seq = self._next_seq
            for m in fresh:
                header = format_source_header(
                    platform=m.platform,
                    chat_label=m.chat_label,
                    chat_type=m.chat_type,
                    sender_label=m.sender_label,
                )
                rows.append(
                    {
                        "seq": seq,
                        "text": header + m.text,
                        "sender_label": m.sender_label,
                        "platform": m.platform,
                        "event_id": m.event_id,
                        "occurred_at": naive_local(m.occurred_at),
                    }
                )
                seq += 1
            written = persist_buffered_user_rows(self.cid, session_id, rows, conn)
        for row, m in zip(rows, fresh, strict=True):
            self.history.append(Message(role=MessageRole.USER, content=row["text"]))
            self._history_stamps.append(m.occurred_at)
            self._history_seqs.append(row["seq"])
        self._next_seq = seq
        return written

    def new_session(self) -> str:
        """开启新会话（/#new-s）：一个事务内旧 active 置 closed + 新 active；清空内存上下文。"""
        self._start_new_session()
        return t("cli.chat.new_session")

    def _start_new_session(self) -> None:
        """轮换会话行（PG 可用时）并重置内存上下文 / 时间戳 / 时间感知。"""
        if self._session_pg_ok:
            try:
                self._session = rotate_session(self.cid)
            except Exception as exc:  # noqa: BLE001 —— 轮换失败退内存模式，不阻断对话
                self._session_pg_ok = False
                logger.warning(f"会话轮换失败，内存模式继续：{type(exc).__name__}: {exc}")
        self.history = [Message(role=MessageRole.SYSTEM, content=self._system_prompt)]
        self._history_stamps = [None]
        self._history_seqs = [None]
        self._last_usage = None
        self._usage_at = 0
        self._awareness.reset()
        self._next_seq = 1

    def _load_context_from_pg(self) -> None:
        """从 PG 组装内存上下文：最后一条 compact 行 + 其水位线之后的消息（§4.4 ①）。"""
        if self._session is None:
            return
        with bus_store_connect() as conn:
            loaded = load_context(conn, self._session.session_id)
        messages: list[Message] = [Message(role=MessageRole.SYSTEM, content=self._system_prompt)]
        stamps: list[datetime.datetime | None] = [None]
        seqs: list[int | None] = [None]
        for row in loaded.rows:
            if row["kind"] == "system":
                continue
            if row["kind"] == "compact":
                # 摘要行还原成 user 消息（与注入块同语义：系统给的记忆，不是对方说的话）
                role = MessageRole.USER
                content = SUMMARY_PREFIX + (row["content"] or "")
            else:
                role = MessageRole.USER if row["kind"] == "user" else MessageRole.ASSISTANT
                content = row["content"]
            messages.append(
                Message(
                    role=role,
                    content=content,
                    blocks=blocks_from_json(row.get("blocks")) or [],
                    reasoning_content=row.get("reasoning_content"),
                )
            )
            stamps.append(row.get("occurred_at"))
            seqs.append(row.get("seq"))
        self.history = messages
        self._history_stamps = stamps
        self._history_seqs = seqs
        self._next_seq = loaded.next_seq

    def _maybe_rotate_idle(self) -> None:
        """空闲轮换：会话行 last_active 超过 session_idle_hours → 换新会话（§4.4）。"""
        if not self._session_pg_ok or self._session is None:
            return
        idle_limit = datetime.timedelta(hours=_chat_config.session_idle_hours)
        if datetime.datetime.now() - self._session.last_active < idle_limit:
            return
        logger.info(
            f"会话空闲超过 {_chat_config.session_idle_hours} 小时，轮换新会话"
            f"（旧 {self._session.session_id}）"
        )
        self._start_new_session()

    def _role_model(self) -> str | None:
        """该角色绑定的模型（服务缺失 / 出错 = None，用全局默认）。"""
        if self.cid is None or not bus_character_model.bound:
            return None
        try:
            return bus_character_model(self.cid) or None
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"角色模型读取失败（{self.cid}）：{exc}")
            return None

    def set_model(self, model_id: str) -> str:
        """切换模型（立即生效并持久到角色绑定）；id 不在可用列表时不切换。"""
        if model_id in self.available_models or model_id in self.engine.providers.all_model_refs():
            # 模型是会话状态（不是 loop 的），改这里即可——ask() 每轮按调用传给 loop
            self.model_id = model_id
            self._degraded_model = None  # 手动切模型：退出降级模式
            if self.cid and bus_character_set_model.bound:
                try:
                    bus_character_set_model(self.cid, model_id)
                except Exception as exc:  # noqa: BLE001 —— 持久化失败不影响本次切换
                    logger.warning(f"角色模型绑定写入失败（{self.cid}）：{exc}")
            return t("cli.chat.model_switched", model=model_id)
        hint = "\n".join(f"  {mid}" for mid in self.available_models)
        return t("cli.chat.model_unknown", model=model_id, models=hint)

    def close(self) -> None:
        """释放会话占用的资源。幂等，可安全多次调用。

        当前会话无外部资源（浏览器方案已移除，联网搜索走 Tavily API），
        保留方法以兼容调用方（TUI / repl 的退出路径）。
        """

    def run_command(self, parsed: ParsedCommand) -> CommandResult:
        """执行一条已解析的对话指令，返回 UI 层需要的结果。"""
        if parsed.name in {"quit", "exit"}:
            return CommandResult(text="", quit=True)
        if parsed.name == "help":
            return CommandResult(text=tui_command_help())
        if parsed.name in {"new-s", "#new-s"}:
            return CommandResult(text=self.new_session())
        if parsed.name == "new":
            # 手动 compact：与阈值触发同一套流程（① 事件抽取 → ② 摘要），不是清空
            try:
                done = self._maybe_compact(manual=True)
            except CompactFailed as exc:
                logger.error(f"/#new 压缩失败：{exc}")
                return CommandResult(text=t("cli.chat.compact_failed"))
            return CommandResult(
                text=t("cli.chat.compact_done") if done else t("cli.chat.compact_nothing")
            )
        if parsed.name == "clear":
            return CommandResult(text="", clear=True)
        if parsed.name == "model":
            if parsed.arg:
                return CommandResult(text=self.set_model(parsed.arg))
            marker = t("cli.chat.default_marker")
            models = "\n".join(
                f"  {mid}{'  ' + marker if mid == self._default_model else ''}"
                for mid in self.available_models
            )
            return CommandResult(
                text=t("cli.chat.current_model", model=self.model_id, models=models)
            )
        return CommandResult(text=t("cli.chat.unknown_command", name=parsed.name))

    def ask(
        self,
        text: str,
        should_stop: Callable[[], bool] | None = None,
        *,
        platform: str = "TUI",
        source_header: str | None = None,
        on_tool: Callable[[str, str], None] | None = None,
        on_stall: Callable[[str], None] | None = None,
        on_degraded: Callable[[str], None] | None = None,
        turn_id: str | None = None,
        tool_trigger: dict | None = None,
    ) -> Iterator[str]:
        """发送一条用户消息，流式返回 Aris 回复。

        走 agent loop（LLM ↔ 工具）：文本增量逐段 yield，工具调用与结果
        经 on_tool 回调通知；首字占位经 on_stall、降级经 on_degraded 通知。
        回复完成后把该轮问答写入对话日志。
        若 should_stop 回调返回 True，则中断并回滚未完成的 user 消息。
        """
        # 段头拼进消息内容（§4.4：写入后不再重写；连续段打由调用方判定）
        if source_header is not None:
            user_content = source_header + text
        else:
            user_content = (
                format_source_header(
                    platform=platform, chat_label="", chat_type="frontend", sender_label=""
                )
                + text
            )
        self._maybe_rotate_idle()
        # 阈值检查:到阈值先 ① 事件抽取 ② 摘要,再做本轮回复(契约 §4.21)。
        # 放在本轮用户消息入历史之前:压缩行与本轮消息的 seq 顺序才不会交错。
        try:
            self._maybe_compact()
        except CompactFailed as exc:
            logger.error(f"上下文压缩失败，本轮不回复：{exc}")
            yield t("cli.chat.compact_failed")
            return
        user_seq = self._next_seq
        self._next_seq += 1
        self.history.append(Message(role=MessageRole.USER, content=user_content))
        self._history_stamps.append(datetime.datetime.now())
        self._history_seqs.append(user_seq)
        interrupted = False
        done_reasoning: str | None = None
        tool_records: list[dict] = []
        reply = ""
        produced = False
        attempts: list[float | None] = [None, *fallback_ratios()]
        tool_context = ToolContext(cid=self.cid, turn_id=turn_id, trigger=tool_trigger)
        for index, ratio in enumerate(attempts):
            # 被提供方拒绝超长:按 85/70/50/35% 逐级压缩后重试(契约 §4.21 第三手)
            if index > 0:
                if produced or not self._compact(force_ratio=ratio, renumber_last=True):
                    logger.error("压缩后仍无法请求；请用 /#new-s 开新会话")
                    yield t("cli.chat.compact_failed")
                    return
                # 压缩行占了新 seq：本轮用户消息(尚未落库)重编号,保持插入顺序
                user_seq = self._history_seqs[-1] or user_seq
            try:
                for event in self.runtime.loop.iter_events(
                    self._build_request(text),
                    model_id=self.model_id,
                    tools_enabled=self.tools_enabled,
                    thinking=self._resolve_thinking(),
                    error_text=self._resolve_error_text(),
                    should_stop=should_stop,
                    tool_context=tool_context,
                ):
                    if event.type == LoopEventType.DELTA:
                        produced = True
                        yield event.content
                    elif event.type == LoopEventType.TOOL:
                        tool_records.append({"name": event.name, "result": event.result})
                        if on_tool is not None:
                            on_tool(event.name, event.result)
                    elif event.type == LoopEventType.STALL:
                        if on_stall is not None:
                            on_stall(event.content)
                    elif event.type == LoopEventType.INTERRUPTED:
                        interrupted = True
                        break
                    elif event.type == LoopEventType.DONE:
                        reply = event.content
                        done_reasoning = event.reasoning_content or None
                        if event.usage:
                            self._last_usage = event.usage
                            self._usage_at = len(self.history)
                        if event.degraded and on_degraded is not None:
                            # fallback 条目生效（§4.2 不粘滞：仅通知，不改下一轮起点）
                            on_degraded(event.model_id)
                break
            except ContextOverflowError as exc:
                logger.warning(f"提供方拒绝超长请求（{exc}），压缩后重试")
                continue
        if interrupted:
            if self.history and self.history[-1].role == MessageRole.USER:
                self.history.pop()  # 撤掉未完成轮次的用户消息
                self._history_stamps.pop()
                self._history_seqs.pop()
            return
        self.history.append(Message(role=MessageRole.ASSISTANT, content=reply))
        now = datetime.datetime.now()
        self._history_stamps.append(now)
        self._history_seqs.append(self._next_seq)
        assistant_seq = self._next_seq
        self._next_seq += 1
        self._append_log(text, reply)
        if self._session_pg_ok and self._session is not None:
            assert self.cid is not None
            record = TurnRecord(
                cid=self.cid,
                session_id=self._session.session_id,
                user_text=user_content,
                reply=reply,
                occurred_at=now,
                user_seq=user_seq,
                assistant_seq=assistant_seq,
                tools=tool_records,
                reasoning_content=done_reasoning,
            )
            try:
                with bus_store_connect() as conn:
                    persist_turn(record, conn)
            except PersistError as exc:
                # §4.27⑩：同事务重试一次仍失败 → 本轮作废（回撤内存）+ 系统提示
                logger.error(f"轮次落库失败（重试后仍失败），本轮作废：{exc}")
                self.history.pop()
                self._history_stamps.pop()
                self._history_seqs.pop()
                self.history.pop()
                self._history_stamps.pop()
                self._history_seqs.pop()
                self._session_pg_ok = False
                yield "\n[系统] 本轮未保存"
            else:
                # 轮末维护窗口：回复已提交,两周记在这里判定(串行队列内同步)
                from ..service.chat import turn_finished as turn_finished_contract

                turn_finished_contract.emit(self.cid, self.model_id, self._session.session_id)

    # ------------------------------------------------------------------ compact

    def _context_limit(self) -> int | None:
        """当前模型的上下文上限（模型元信息）；拿不到就不压缩，不猜。"""
        try:
            _, model = self.engine.providers.resolve(self.model_id)
        except Exception as exc:  # noqa: BLE001 —— 解析失败按未知上限处理
            logger.debug(f"解析上下文上限失败（{self.model_id}）：{exc}")
            return None
        return model.context_length

    def _context_tokens(self) -> int:
        """当前上下文大小：第一手 usage 实测 + 之后的增量估算（第二手）。

        没有 usage 时整段估算（`estimate_tokens`：CJK 约 1 字/token、ASCII 约 4 字符）。
        """
        if self._last_usage and self._usage_at <= len(self.history):
            base = int(
                self._last_usage.get("prompt_tokens") or self._last_usage.get("total_tokens") or 0
            )
            extra = sum(estimate_tokens(m.content or "") for m in self.history[self._usage_at :])
            return base + extra
        return sum(estimate_tokens(m.content or "") for m in self.history)

    def _maybe_compact(self, *, manual: bool = False) -> bool:
        """阈值检查；到了就压缩。手动（/#new）不受阈值限制。"""
        cfg = get_compact_config()
        tokens = self._context_tokens()
        decision = decide(
            context_tokens=tokens,
            context_limit=self._context_limit(),
            config=cfg,
            reserve=cfg.output_reserve,
        )
        if manual and decision.threshold == 0:
            # 上限未知也能手动压缩：目标按占比算
            decision = replace(
                decision, should=True, target=max(1, int(tokens * cfg.small_context_ratio))
            )
        if not decision.should:
            return False
        logger.info(
            f"上下文 {tokens} tokens 达到阈值 {decision.threshold}，"
            f"开始压缩（目标 {decision.target}）"
        )
        return self._compact(target=decision.target)

    def _compact(
        self,
        *,
        target: int | None = None,
        force_ratio: float | None = None,
        renumber_last: bool = False,
    ) -> bool:
        """① 事件抽取 → ② 摘要（滚动合并）→ ③ 双写 + 重建内存历史。

        失败抛 `CompactFailed`（契约：整轮失败、不回复、原文保留）。
        没有可压缩的段时返回 False（不算失败）。
        """
        cfg = get_compact_config()
        if force_ratio is not None:
            # 被拒绝超长后的逐级回退：目标与尾部一起缩小
            base = self._context_limit() or self._context_tokens()
            target = max(1, int(base * force_ratio))
        if target is None:
            target = max(1, int(self._context_tokens() * cfg.small_context_ratio))
        tail_messages = cfg.tail_messages
        if force_ratio is not None:
            tail_messages = max(0, int(cfg.tail_messages * force_ratio))
        split = split_history(
            self.history,
            tail_messages=tail_messages,
            stamps=self._history_stamps,
            seqs=self._history_seqs,
        )
        if not split.segment:
            logger.debug("没有可压缩的对话段（只剩尾部）")
            return False
        self._extract_for_compact(split)
        summary = self._summarize(split.segment, split.previous_summary, target)
        if not summary.strip():
            raise CompactFailed("摘要为空")
        compact_seq = self._next_seq
        self._next_seq += 1
        covers = max((seq for seq in split.segment_seqs if seq), default=0)
        self._persist_compact(summary, covers_upto_seq=covers, seq=compact_seq)
        self.history = [
            self.history[0],
            Message(role=MessageRole.USER, content=SUMMARY_PREFIX + summary),
            *split.tail,
        ]
        self._history_stamps = [None, datetime.datetime.now(), *split.tail_stamps]
        self._history_seqs = [None, compact_seq, *split.tail_seqs]
        if renumber_last and self._history_seqs[-1] is not None:
            # 尾部最后一条是本轮尚未落库的用户消息：给它排在摘要行之后的新 seq
            self._history_seqs[-1] = self._next_seq
            self._next_seq += 1
        self._last_usage = None
        self._usage_at = len(self.history)
        logger.info(f"上下文已压缩：摘要 + 尾部 {len(split.tail)} 条")
        return True

    def _extract_for_compact(self, split: SplitHistory) -> None:
        """① 事件抽取（记忆模块可用且角色绑了记忆库时）。失败 = 本轮失败（契约）。"""
        if not bus_memory_maintain_extract.bound or not bus_memory_library_for.bound:
            return
        cid = self.cid
        if cid is None:
            return
        library_id = bus_memory_library_for(cid)
        if not library_id:
            logger.debug("角色未绑定记忆库，跳过事件抽取（T16 前正常）")
            return
        session_id = self._session.session_id if self._session is not None else ""
        payload: list[JsonObject] = [
            {
                "role": str(msg.role),
                "content": msg.content or "",
                "ref": f"{session_id}:{seq}" if seq else f"{session_id}:?#{index}",
                "occurred_at": stamp.isoformat() if stamp else None,
                "session_id": session_id,
            }
            for index, (msg, stamp, seq) in enumerate(
                zip(
                    split.segment,
                    split.segment_stamps,
                    split.segment_seqs,
                    strict=True,
                )
            )
        ]
        try:
            bus_memory_maintain_extract(cid, library_id, payload, model_id=self.model_id)
        except Exception as exc:
            logger.error(f"事件抽取失败，本轮不压缩不回复：{exc}")
            raise CompactFailed(f"事件抽取失败：{exc}") from exc

    def _summarize(self, segment: list[Message], previous: str | None, target: int) -> str:
        """② 摘要调用：工具数组保持不变（空白名单），维护标记。"""
        request = summary_request(self._system_prompt, segment, previous_summary=previous)
        assert request[-1].content is not None
        request[-1] = replace(
            request[-1],
            content=request[-1].content
            + f"\n\n目标长度：约 {target} tokens 以内，优先保留重要内容。",
        )
        text = ""
        for event in self.runtime.loop.iter_events(
            request,
            model_id=self.model_id,
            tools_enabled=True,
            thinking=None,
            tool_context=ToolContext(cid=self.cid, allowed_tools=()),
            maintenance=True,
        ):
            if event.type == LoopEventType.DONE:
                text = event.content or ""
        return text

    def _persist_compact(self, summary: str, *, covers_upto_seq: int, seq: int) -> None:
        """③ 写会话历史的 compact 行（记忆库不再存总结：事件已覆盖记忆产物）。"""
        if self._session_pg_ok and self._session is not None:
            assert self.cid is not None
            try:
                with bus_store_connect() as conn:
                    write_compact_row(
                        conn,
                        cid=self.cid,
                        session_id=self._session.session_id,
                        seq=seq,
                        summary=summary,
                        covers_upto_seq=covers_upto_seq,
                    )
            except Exception as exc:
                raise CompactFailed(f"compact 行落库失败：{exc}") from exc

    def _append_log(self, user_text: str, reply: str) -> None:
        """把一轮问答按人类可读格式追加到当日对话日志。"""
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        with _chat_log_path(self._log_dir).open("a", encoding="utf-8") as f:
            f.write(f"[{ts}] 用户: {user_text}\n")
            f.write(f"[{ts}] Aris: {reply}\n")

    def _resolve_thinking(self) -> str | None:
        """思考档位优先级：显式（构造参数 / 命令）> 角色级 > None（engine 用模型级）。

        §4.3.1：档位字符串原样透传，不做映射；非 reasoning 模型由 engine 忽略。
        """
        if self.thinking is not None:
            return self.thinking
        cid = self.cid
        if cid is None:
            return None
        try:
            role_level = bus_character_thinking(cid)
        except Exception as exc:  # noqa: BLE001 —— 角色级解析失败按不覆盖处理
            logger.debug(f"角色级思考档位解析失败（{self.cid}）：{exc}")
            return None
        return role_level or None

    def _resolve_error_text(self) -> str | None:
        """角色级报错文案（custom 态用）；None = 回落全局 settings.llm_error_text。"""
        cid = self.cid
        if cid is None:
            return None
        try:
            return bus_character_error_text(cid) or None
        except Exception as exc:  # noqa: BLE001 —— 取不到角色文案就回落全局
            logger.debug(f"角色级报错文案解析失败（{self.cid}）：{exc}")
            return None

    def _memory_inject_text(self, now: datetime.datetime) -> str:
        """取常驻四块注入文本（§6.1）；服务缺失/未绑定/失败一律空串，不阻断对话。"""
        if self.cid is None or not bus_memory_inject_context.bound:
            return ""
        try:
            return bus_memory_inject_context(self.cid, now=now) or ""
        except Exception as exc:  # noqa: BLE001 —— 注入失败只降级，绝不阻断对话
            logger.warning(
                f"记忆注入取数失败（cid={self.cid}），跳过本轮注入：{type(exc).__name__}: {exc}"
            )
            return ""

    def _memory_extras(self, query: str | None) -> str:
        """本轮要拼在末条 user 末尾的附加记忆:随机回忆 → 昵称提示 → 兜底检索。

        顺序即语义:兜底检索结果永远在最末(契约 §6.2)。
        """
        if self.cid is None:
            return ""
        parts: list[str] = []
        if bus_memory_pending_recall.bound:
            try:
                recall = bus_memory_pending_recall(self.cid) or ""
                if recall:
                    parts.append(recall)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"待注入回忆读取失败:{exc}")
        if bus_memory_identity_tips.bound:
            try:
                parts.extend(bus_memory_identity_tips(self.cid) or [])
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"昵称提示读取失败:{exc}")
        if query and bus_memory_fallback_context.bound:
            try:
                fallback = bus_memory_fallback_context(self.cid, query) or ""
                if fallback:
                    parts.append(fallback)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"兜底记忆检索失败:{exc}")
        return "\n".join(parts)

    def _build_request(self, query: str | None = None) -> list[Message]:
        """组装本轮请求副本：time_gap 行与时间感知注入只改副本，不写历史。"""
        now = datetime.datetime.now()
        request: list[Message] = []
        prev_stamp: datetime.datetime | None = None
        gap_minutes = _chat_config.time_gap_minutes
        show_tz = self._awareness.show_timezone
        for msg, stamp in zip(self.history, self._history_stamps, strict=True):
            content = msg.content
            if (
                stamp is not None
                and gap_minutes > 0
                and prev_stamp is not None
                and stamp - prev_stamp >= datetime.timedelta(minutes=gap_minutes)
            ):
                # 相邻消息间隔超限：该消息前插一行时间（取消息自身的时刻）
                content = format_time_line(stamp, show_timezone=show_tz) + chr(10) + (content or "")
                self._awareness.mark_known(stamp)
            if stamp is not None:
                prev_stamp = stamp
            request.append(replace(msg, content=content))
        if self._awareness.due(now):
            for index in range(len(request) - 1, -1, -1):
                if request[index].role == MessageRole.USER:
                    msg = request[index]
                    line = format_time_line(now, show_timezone=show_tz)
                    line += chr(10) + (msg.content or "")
                    request[index] = replace(msg, content=line)
                    break
            self._awareness.mark_known(now)
        # 记忆注入：常驻四块在末条 user 开头(§6.1),随机回忆 / 昵称提示 / 兜底检索在末尾
        inject_text = self._memory_inject_text(now)
        extras = self._memory_extras(query)
        if inject_text or extras:
            for index in range(len(request) - 1, -1, -1):
                if request[index].role == MessageRole.USER:
                    msg = request[index]
                    content = msg.content or ""
                    if inject_text:
                        content = inject_text + chr(10) + content
                    if extras:
                        content = content + chr(10) + extras
                    request[index] = replace(msg, content=content)
                    break
        return request

    def repl(self) -> int:
        """进入交互式对话循环。

        终端环境走全屏 TUI（输出区在上、输入框在底部、ESC 两次中断、
        Ctrl-C 退出）；非终端（管道/重定向）回退简单 input() 循环。
        """
        if sys.stdin.isatty():
            from .tui import ChatTUI

            return ChatTUI(self).run()

        # 非终端回退：逐行问答，Ctrl-C 中断本次回复
        print(t("cli.chat.repl_start"))
        while True:
            _discard_pending_input()  # 清掉上一轮回复期间残留的输入
            try:
                user_text = input(PROMPT_USER).strip()
            except EOFError, KeyboardInterrupt:
                print()
                break
            if not user_text:
                continue
            parsed = parse_command(user_text)
            if parsed is not None:
                result = self.run_command(parsed)
                if result.quit:
                    break
                if result.clear:
                    print("\n" * 3)  # 非终端没有界面可清，仅刷屏分隔
                if result.text:
                    print(result.text)
                continue
            print(PROMPT_ARIS, end="", flush=True)
            for delta in self.ask(
                user_text,
                on_tool=lambda name, result: print(
                    t(
                        "cli.chat.tool_call",
                        name=name,
                        result=result[: _chat_config.tool_result_preview_len],
                    )
                    + "\n",
                    end="",
                    flush=True,
                ),
                on_stall=lambda text: print(t("cli.chat.stall", text=text), end="", flush=True),
                on_degraded=lambda m: print(t("cli.chat.degraded", model=m), end="", flush=True),
            ):
                print(delta, end="", flush=True)
            print()
        self.close()  # 释放浏览器等会话资源
        return 0
