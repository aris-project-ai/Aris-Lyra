"""autorun 决策门控（§4.11 / §4.12）：gate 三档与 no_decision_action。

gate=always 必须决策，不吃 no_decision_action；判「不」是正常结果不是失败。
状态不存已验证结果；决策 state = 人设 + 最近逐字消息（无工具/思考链）+ 任务上下文。
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from typing import Any

from loguru import logger

from aris.core.connection.decision.conf import DecisionConfig, get_decision_config
from aris.core.connection.decision.gate import autorun_question, decide_bool
from aris.core.connection.llm.config import load_providers
from aris.infra import paths
from aris.infra.settings import get_settings
from aris.service.chat.history import recent as bus_chat_history_recent

from .conf import AutorunConfig, get_autorun_config


class AutorunGateError(RuntimeError):
    """gate=always 严格失败或非法配置（写 last_error，不投递会话）。"""


def build_autorun_state(
    task: dict,
    *,
    config: DecisionConfig | None = None,
    recent_provider: Callable[[str, int], list[dict]] | None = None,
) -> dict[str, Any]:
    """组装结构化决策 state：人设 + 最近逐字正文（无工具/思考链）+ 任务上下文。"""
    cfg = config or get_decision_config()
    cid = str(task["cid"])
    persona = ""
    prompt_path = paths.characters_dir() / cid / "prompt.md"
    with suppress(OSError):
        persona = prompt_path.read_text(encoding="utf-8")
    if cfg.persona_max_chars > 0 and len(persona) > cfg.persona_max_chars:
        persona = persona[: cfg.persona_max_chars]

    rows: list[Any]
    if recent_provider is not None:
        rows = recent_provider(cid, cfg.history_size)
    else:
        page = bus_chat_history_recent(cid=cid, limit=cfg.history_size)
        rows = list(page.get("messages", []))
    messages = [
        {
            "sender": str(r.get("sender_label") or r.get("speaker") or ""),
            "text": str(r.get("content") or ""),
        }
        for r in rows
        if r.get("kind") in ("user", "assistant") and r.get("content")
    ]
    payload = task.get("payload") or {}
    return {
        "persona": persona,
        "messages": messages,
        "task": {
            "name": task.get("name", ""),
            "prompt": payload.get("prompt", ""),
            "trigger_type": task.get("trigger_type", ""),
            "trigger_expr": task.get("trigger_expr", ""),
            "timezone": task.get("timezone", ""),
        },
    }


def decide_autorun(
    task: dict,
    *,
    autorun_config: AutorunConfig | None = None,
    decision_config: DecisionConfig | None = None,
    decide_fn: Callable[[dict[str, Any]], tuple[bool, bool]] | None = None,
    state_provider: Callable[[dict], dict[str, Any]] | None = None,
) -> bool:
    """返回本次是否执行；gate=always 严格失败时抛 AutorunGateError。

    decide_fn / state_provider 仅供测试注入；生产走决策门控包装。
    """
    acfg = autorun_config or get_autorun_config()
    gate = str(task.get("gate") or "auto")
    if gate == "never":
        return True
    dcfg = decision_config or get_decision_config()
    state = (state_provider or build_autorun_state)(task)
    if decide_fn is not None:
        allowed, degraded = decide_fn(state)
    else:
        providers = load_providers(get_settings().llm_providers_file)
        verdict = decide_bool(providers, dcfg, state=state, question=autorun_question(dcfg))
        allowed, degraded = verdict.allowed, verdict.degraded
    if not degraded:
        if not allowed:
            logger.info(f"autorun 决策判「不执行」（task={task.get('id')}）")
        return allowed

    if gate == "always":
        raise AutorunGateError("gate=always 必须决策，但决策模型不可用或调用失败")
    action = acfg.no_decision_action
    if action == "deliver":
        logger.warning(
            f"autorun 决策不可用（{task.get('id')}）：no_decision_action=deliver，投给会话主 LLM"
        )
        return True
    if action == "skip":
        logger.error(f"autorun 决策不可用（{task.get('id')}）：no_decision_action=skip，本次不执行")
        return False
    raise AutorunGateError(f"autorun.toml 的 no_decision_action 非法：{action!r}")


__all__ = ["AutorunGateError", "build_autorun_state", "decide_autorun"]
