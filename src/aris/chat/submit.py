"""chat.submit 入站契约（§4.4）：同步只入队、不调模型、立即返回。

拒绝原因（plan §4.4 例举）：unknown_cid / disabled / store_unavailable /
llm_unavailable / queue_full / session_stale。普通消息永不因缓冲满被拒
（溢出走丢最旧 + 预览，§4.4）；queue_full 仅作管线关闭 / 饱和的保护分支。

批次 / 控制项执行器：S6 用内置默认路径（复用现有引擎；无生产者时不会触发），
S9 / S11 接线平台与 WebChat 后由 set_executors 注入真正投递。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from loguru import logger

from aris.service.behavior.loop import run as bus_behavior_loop_run
from aris.service.character import error_text as bus_character_error_text
from aris.service.chat import control as bus_chat_control
from aris.service.chat import control_reply as bus_chat_control_reply
from aris.service.chat import drain as bus_chat_drain
from aris.service.chat import submit as bus_chat_submit
from aris.service.chat.history import flush_buffered as bus_chat_history_flush_buffered
from aris.service.platforms import send as bus_platforms_send
from aris.service.store import ensure_started as bus_store_ensure_started
from aris.service.store import ready as bus_store_ready
from aris.service.store import startup_state as bus_store_startup_state

from ..core.connection.llm.error_text import format_llm_error
from ..core.connection.llm.errors import StoreStartupError
from ..i18n import t
from ..infra.settings import get_settings, has_secret
from .conf import ChatConfig, get_chat_config
from .queue import (
    CONTROL_ITEMS,
    ControlItem,
    FlushItem,
    InboundMessage,
    MessageBatch,
    PipelineClosed,
    drain_all,
    fail_all_pipelines,
    get_pipeline,
    reset_registry,
    set_startup_gate,
    wake_all_pipelines,
)
from .session import ChatSession, active_session_id, format_source_header


@dataclass(frozen=True)
class SubmitResult:
    """chat.submit 返回：是否受理 + 拒绝原因 + 所属批次。"""

    accepted: bool
    reason: str = ""
    batch_id: str = ""


# 执行器注入点（S6 内置默认；S9 / S11 覆盖）
_batch_executor: Callable[[MessageBatch], None] | None = None
_control_executor: Callable[[ControlItem], None] | None = None
_flush_executor: Callable[[FlushItem], int] | None = None

# S10.6 lazy：PG 首次后台启动时的入队等待与失败回执
STARTUP_POLL_INTERVAL = 0.5
_startup_watcher: threading.Thread | None = None
_startup_failure_reason = ""


def set_executors(
    batch_executor: Callable[[MessageBatch], None],
    control_executor: Callable[[ControlItem], None],
    flush_executor: Callable[[FlushItem], int] | None = None,
) -> None:
    """注入批次 / 控制项执行器（S9 / S11 接线；S6 用内置默认）。"""
    global _batch_executor, _control_executor
    _batch_executor = batch_executor
    _control_executor = control_executor
    if flush_executor is not None:
        _flush_executor = flush_executor


def _default_flush_executor(item: FlushItem) -> int:
    """内置冲刷执行器：写进当前会话历史（只随命中调用）。"""
    return _session_for(item.cid).flush_external(item.messages)


def _trigger_of(batch: MessageBatch) -> dict | None:
    """本轮触发来源快照：合批时取第一个 direct / mention 源，其次第一个平台消息。

    `send_message` 用它拿 `event_id`（quote）与 `alias`（省略 target 时回落本轮来源）。
    """
    msgs = list(batch.messages)
    picked = next((m for m in msgs if m.trigger in ("direct", "mention")), None)
    if picked is None:
        picked = next((m for m in msgs if m.account_id and m.platform != "TUI"), None)
    if picked is None:
        return None
    return {
        "platform": picked.platform,
        "account_id": picked.account_id,
        "chat_id": picked.chat_id,
        "alias": picked.chat_label,
        "event_id": picked.event_id,
        "sender_label": picked.sender_label,
    }


def _default_batch_executor(batch: MessageBatch) -> None:
    """内置批次执行器：复用现有引擎跑一轮（S6 临时路径，S9 统一投递）。"""

    logger.info(
        f"执行批次 {batch.batch_id}（cid={batch.cid}，{len(batch.messages)} 条；平台投递待 S9）"
    )
    session = _session_for(batch.cid)
    pipeline = get_pipeline(
        batch.cid,
        config=get_chat_config(),
        batch_executor=_default_batch_executor,
        control_executor=_default_control_executor,
        flush_executor=_default_flush_executor,
    )
    interrupt = pipeline.interrupt
    overflow = batch.overflow_block()
    trigger = _trigger_of(batch)
    for index, message in enumerate(batch.messages):
        if interrupt.stop_requested():
            # 打断请求在本条开始前到达（封批落在上一条完成之后）：本条起整段回队重跑
            pipeline.requeue(batch.messages[index:])
            interrupt.clear()
            return
        interrupt.start_turn()
        stop_seen = False

        def _should_stop() -> bool:
            nonlocal stop_seen

            if interrupt.stop_requested():
                stop_seen = True
                return True
            return False

        # 把真实平台来源拼进段头；否则默认 TUI 段头会让模型误判为前端流而豁免 send_message
        source_header = format_source_header(
            platform=message.platform,
            chat_label=message.chat_label,
            chat_type=message.chat_type,
            sender_label=message.sender_label,
        )
        chunks: list[str] = []
        for delta in session.ask(
            message.text,
            should_stop=_should_stop,
            turn_id=batch.batch_id,
            tool_trigger=trigger,
            platform=message.platform,
            source_header=source_header,
        ):
            interrupt.mark_output()  # 已产出 content：此后才允许打断（S11.2.5）
            chunks.append(delta)
        reply = "".join(chunks)
        if overflow is not None:
            # 溢出系统块随本批首个回复来源送达（S9 接线后由平台层发出）
            logger.info(f"溢出系统块待投递（S9）：{overflow[:60]}…")
            overflow = None
        logger.info(f"批次 {batch.batch_id} 回复（{len(reply)} 字符；投递待 S9）")
        if interrupt.stop_requested():
            # 打断请求在本条期间到达：stop_seen = ask 已回滚本条（含本条回队）；
            # 否则本条已正常完成，只回队其后剩余条目（S11.2.5：不写 partial 历史）
            pipeline.requeue(batch.messages[index if stop_seen else index + 1 :])
            interrupt.clear()
            return


def _default_control_executor(item: ControlItem) -> None:
    """内置控制项执行器：/#new-s 完整；/#new 与 /#model 空壳（§8.4 / §8.4a）。"""

    if item.depth == "full" and item.name == "new-s":
        session = _session_for(item.cid)
        session.new_session()
        logger.info(f"控制项 /#new-s 执行完毕（cid={item.cid}）：新 active 会话已建")
        return
    logger.warning(
        f"控制项 /#{item.name} 未就绪（深度={item.depth}），已忽略且不产生副作用（cid={item.cid}）"
    )


def _flush_buffered(cid: str, messages: list[InboundMessage]) -> int:
    """总线契约 chat.history.flush_buffered：经该 cid 管线串行冲刷落库。"""
    pipeline = get_pipeline(
        cid,
        batch_executor=_batch_executor or _default_batch_executor,
        control_executor=_control_executor or _default_control_executor,
        flush_executor=_flush_executor or _default_flush_executor,
        config=get_chat_config(),
        audit=_audit_overflow,
    )
    return pipeline.submit_flush(messages).wait_for_result()


_sessions: dict[str, ChatSession] = {}


def _session_for(cid: str) -> ChatSession:
    """懒建该 cid 的 ChatSession（内置执行器专用；S9 统一会话管理层）。"""
    session = _sessions.get(cid)
    if session is None:
        session = ChatSession(cid=cid)
        _sessions[cid] = session
    return session


def submit(inbound: InboundMessage, *, config: ChatConfig | None = None) -> SubmitResult:
    """chat.submit：校验后入该 cid 管线；同步返回，不调模型（§4.4 入站契约）。"""
    chat_config = config or get_chat_config()
    if not inbound.cid or not inbound.cid.strip():
        return SubmitResult(accepted=False, reason="unknown_cid")
    if not bus_behavior_loop_run.bound:
        return SubmitResult(accepted=False, reason="llm_unavailable")
    if not bus_store_ready.bound or not bus_store_ready():
        state = bus_store_startup_state() if bus_store_startup_state.bound else {}
        st = str(state.get("state", ""))
        if st in ("idle", "starting", "failed"):
            return _submit_deferred(inbound, chat_config, state)
        return SubmitResult(accepted=False, reason="store_unavailable")
    if inbound.session_id is not None and inbound.session_id != active_session_id(inbound.cid):
        return SubmitResult(accepted=False, reason="session_stale")
    try:
        pipeline = get_pipeline(
            inbound.cid,
            batch_executor=_batch_executor or _default_batch_executor,
            control_executor=_control_executor or _default_control_executor,
            flush_executor=_flush_executor or _default_flush_executor,
            config=chat_config,
            audit=_audit_overflow,
        )
        batch_id = pipeline.submit(inbound)
    except PipelineClosed:
        return SubmitResult(accepted=False, reason="disabled")
    except Exception as exc:  # noqa: BLE001 —— 入队饱和等保护分支：只拒新消息，不崩调用方
        logger.warning(f"chat.submit 入队失败（cid={inbound.cid}）：{type(exc).__name__}: {exc}")
        return SubmitResult(accepted=False, reason="queue_full")
    return SubmitResult(accepted=True, batch_id=batch_id)


def _submit_deferred(inbound: InboundMessage, config: ChatConfig, state: dict) -> SubmitResult:
    """lazy 首次启动：关闸门入队排队，后台启动完成后自动放行；失败走角色级报错回执。"""
    logger.info(
        f"lazy 首次使用：入队等待 PostgreSQL 启动（cid={inbound.cid}，state={state.get('state')}）"
    )
    if str(state.get("state")) != "starting" and bus_store_ensure_started.bound:
        bus_store_ensure_started()
    if bus_store_ready.bound and bus_store_ready():
        set_startup_gate(True)  # 启动刚好完成，按正常路径放行
    else:
        set_startup_gate(False)
    try:
        pipeline = get_pipeline(
            inbound.cid,
            batch_executor=_batch_executor or _default_batch_executor,
            control_executor=_control_executor or _default_control_executor,
            flush_executor=_flush_executor or _default_flush_executor,
            config=config,
            audit=_audit_overflow,
        )
        batch_id = pipeline.submit(inbound)
    except PipelineClosed:
        return SubmitResult(accepted=False, reason="disabled")
    except Exception as exc:  # noqa: BLE001 —— 保护分支与正常入队同口径
        logger.warning(f"chat.submit 入队失败（cid={inbound.cid}）：{type(exc).__name__}: {exc}")
        return SubmitResult(accepted=False, reason="queue_full")
    # 先入队再起观察者，避免失败态观察者在消息入队前就清空了管线
    if not (bus_store_ready.bound and bus_store_ready()):
        _ensure_startup_watcher()
    return SubmitResult(accepted=True, batch_id=batch_id)


def _ensure_startup_watcher() -> None:
    """单飞观察后台启动状态，就绪开闸 / 失败回执。"""
    global _startup_watcher
    if _startup_watcher is not None and _startup_watcher.is_alive():
        return
    _startup_watcher = threading.Thread(
        target=_watch_startup, name="chat-startup-watch", daemon=True
    )
    _startup_watcher.start()


def _watch_startup() -> None:
    global _startup_failure_reason
    while True:
        try:
            state = (
                dict(bus_store_startup_state() or {"state": "ready"})
                if bus_store_startup_state.bound
                else {"state": "ready"}
            )
        except Exception as exc:  # noqa: BLE001 —— 探活异常按失败回执
            logger.warning(f"查询 PG 启动状态失败：{exc}")
            state = {"state": "failed", "reason": str(exc)}
        st = str(state.get("state", "ready"))
        if st == "ready":
            set_startup_gate(True)
            wake_all_pipelines()
            return
        if st == "failed":
            _startup_failure_reason = str(state.get("reason") or "数据库启动失败")
            set_startup_gate(True)
            fail_all_pipelines(_deliver_startup_error)
            return
        time.sleep(STARTUP_POLL_INTERVAL)


def _role_error_text(cid: str) -> str | None:
    """角色级报错文案（None = 回落全局）；取不到就回落。"""
    if not cid or not bus_character_error_text.bound:
        return None
    try:
        return bus_character_error_text(cid) or None
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"角色级报错文案解析失败（{cid}）：{exc}")
        return None


def _deliver_startup_error(entry: MessageBatch | ControlItem) -> None:
    """启动失败：按报错文案四态把角色级文案发回受影响批次的来源。"""
    if not isinstance(entry, MessageBatch) or not bus_platforms_send.bound:
        return
    settings = get_settings()
    text = format_llm_error(
        settings.llm_error_mode,
        StoreStartupError(_startup_failure_reason or "数据库启动失败"),
        global_text=settings.llm_error_text,
        role_text=_role_error_text(entry.cid),
    )
    if not text:
        return
    targets = {(m.account_id, m.chat_id) for m in entry.messages if m.account_id and m.chat_id}
    for account_id, chat_id in targets:
        try:
            bus_platforms_send("", text, account_id=account_id, chat_id=chat_id)
        except Exception as exc:  # noqa: BLE001 —— 回执失败不拖垮其余来源
            logger.warning(f"启动失败回执发送失败（{account_id}/{chat_id}）：{exc}")


def submit_control(cid: str, name: str, arg: str = "") -> SubmitResult:
    """控制项入口：平台层拦截 /# 命令后调用（§4.4「命令与控制项」）。"""
    depth = CONTROL_ITEMS.get(name)
    if depth is None:
        # 未命中指令表的 /#XXX 不是错误：剥前缀按普通消息进模型（等价 @）
        raise ValueError("非控制项命令：/#" + name)
    try:
        pipeline = get_pipeline(
            cid,
            batch_executor=_batch_executor or _default_batch_executor,
            control_executor=_control_executor or _default_control_executor,
            config=get_chat_config(),
            audit=_audit_overflow,
        )
        pipeline.submit_control(ControlItem(cid=cid, name=name, arg=arg, depth=depth))
    except PipelineClosed:
        return SubmitResult(accepted=False, reason="disabled")
    return SubmitResult(accepted=True)


def control_reply(cid: str, name: str, arg: str = "") -> str | None:
    """通用 /# 控制动作：不进会话历史、不调模型；未命中返回 None。

    帮助文本与各端专属指令归各端（TUI / 平台 / WebChat），这里只放通用动作。
    """
    if name == "model":
        return _model_list(cid) if not arg.strip() else _switch_model(cid, arg)
    depth = CONTROL_ITEMS.get(name)
    if depth is None:
        return None
    if depth == "full" and name == "new-s":
        return _session_for(cid).new_session()
    return t("cli.chat.control_not_ready", name=name)


def _reachable(provider: object) -> bool:
    """配置可达性：本地投影或已配置密钥（不发起真实网络请求）。"""
    if getattr(provider, "origin", "") == "local":
        return True
    return has_secret("llm", getattr(provider, "id", ""), "api_key")


def _model_list(cid: str) -> str:
    """列允许模型：序号 + 可达性 + provider/model + 当前 / 默认标记。"""
    session = _session_for(cid)
    providers = session.engine.providers
    models = providers.chat_models()
    default_model = providers.default_model
    by_id = {p.id: p for p in providers.providers}
    lines: list[str] = []
    for i, ref in enumerate(models, 1):
        provider = by_id.get(ref.split("/", 1)[0])
        mark = "✅" if provider is not None and _reachable(provider) else "❌"
        line = f"  {i}. {mark} {ref}"
        if ref == default_model:
            line += " " + t("cli.chat.default_marker")
        if ref == session.model_id:
            line += t("cli.chat.model_current_marker")
        lines.append(line)
    return t("cli.chat.model_list_title") + "\n".join(lines)


def _switch_model(cid: str, arg: str) -> str:
    """/#model <序号 | provider/model>：会话级切换并持久到角色绑定。"""
    session = _session_for(cid)
    models = session.engine.providers.chat_models()
    arg = arg.strip()
    if arg.isdigit():
        index = int(arg)
        if not 1 <= index <= len(models):
            return t("cli.chat.model_index_invalid", index=index, count=len(models))
        return session.set_model(models[index - 1])
    if "/" in arg:
        allowed = set(models) | set(session.engine.providers.all_model_refs())
        if arg in allowed:
            return session.set_model(arg)
    return t("cli.chat.model_arg_invalid", arg=arg)


def _audit_overflow(target: str, detail: dict) -> None:
    """背压审计：只记条数，不记正文（§4.4）。"""
    try:
        from ..core.audit import audit_event

        audit_event(target, 0.0, True, "dropped=" + str(detail.get("dropped", 0)))
    except Exception as exc:  # noqa: BLE001 —— 审计失败不影响业务（AGENTS §6）
        logger.warning(f"背压审计记录失败：{type(exc).__name__}: {exc}")


def _reset_for_tests() -> None:
    """测试隔离：清管线注册表、执行器注入与启动观察状态。"""
    reset_registry()
    global _batch_executor, _control_executor, _startup_watcher, _startup_failure_reason
    _batch_executor = None
    _control_executor = None
    _flush_executor = None
    _startup_watcher = None
    _startup_failure_reason = ""
    _sessions.clear()


def register() -> None:
    """注册 chat 的总线服务（serve.assemble 显式调用；chat 非可关模块）。"""
    bus_chat_submit.bind(submit)
    bus_chat_control.bind(submit_control)  # 平台层拦截 /# 命令后调用（S9 T5）
    bus_chat_control_reply.bind(control_reply)
    bus_chat_drain.bind(drain_all)
    bus_chat_history_flush_buffered.bind(_flush_buffered)


__all__ = ["SubmitResult", "drain_all", "register", "set_executors", "submit", "submit_control"]
