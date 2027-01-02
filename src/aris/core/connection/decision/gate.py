"""决策门控包装（§4.12 / §4.11）：一次布尔判定的统一入口。

职责：配置检查（mode / model）→ 调用（可重试错误退避重试 1 次）→ 阈值判定。
不做的事（留给调用方）：state 组装（人设 + 环形缓冲 + 任务上下文由调用方拼）、
节流（平台攒批层按 §4.4 做）、fallback（平台降级 probability；autorun 走
`no_decision_action`）。判定「不」是正常结果，不是失败——verdict 用
`degraded` 区分「没判成」与「判了说不」。
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from aris.core.connection.llm.config import ProviderConfig
from aris.core.connection.llm.errors import LLMError, is_retryable

from .base import DecisionAnswer, DecisionQuestion, decide
from .conf import DecisionConfig

# 可重试错误退避重试 1 次的等待（秒）；决策是单前向，不需要指数退避
_RETRY_BACKOFF_S = 1.0


@dataclass(frozen=True)
class DecisionVerdict:
    """一次布尔门控的结果。

    - 真判定：`degraded=False`，`allowed` 是阈值判定结果（判「不」也是真判定）；
    - 降级：`degraded=True`，`reason` 说明原因（mode_off / no_model / error:<类名> /
      invalid_answer），调用方按各自口径走 fallback。
    """

    allowed: bool = False
    degraded: bool = True
    reason: str = "not_configured"
    value: float | None = None
    confidence: float | None = None


def decide_bool(
    providers: ProviderConfig,
    config: DecisionConfig,
    *,
    state: str | dict,
    question: DecisionQuestion,
) -> DecisionVerdict:
    """问一个 boolean（noul）问题并按阈值判定；失败降级不抛（§4.12）。

    state 已由调用方组装好（人设 + 环形缓冲 / 任务上下文）；这里只管
    调用、重试与阈值。可重试错误（429 / 5xx / 超时 / 网络）退避重试 1 次；
    不可重试（鉴权 / 配额 / 配置）不重试。
    """
    if config.mode != "dedicated":
        return DecisionVerdict(reason="mode_off")
    if not config.model:
        return DecisionVerdict(reason="no_model")

    answers: dict[str, DecisionAnswer] | None = None
    for attempt in range(2):
        try:
            answers = decide(
                providers,
                config.model,
                state=state,
                questions=[question],
                timeout_s=config.timeout_seconds,
            )
            break
        except LLMError as exc:
            if not is_retryable(exc) or attempt == 1:
                return DecisionVerdict(reason=f"error:{type(exc).__name__}")
            time.sleep(_RETRY_BACKOFF_S)

    answer = (answers or {}).get(question.qid)
    if answer is None or answer.value is None:
        return DecisionVerdict(reason="invalid_answer")
    value = float(answer.value)
    confidence = answer.confidence
    if value >= config.answer_threshold:
        return DecisionVerdict(
            allowed=True, degraded=False, reason="allow", value=value, confidence=confidence
        )
    return DecisionVerdict(
        allowed=False, degraded=False, reason="deny", value=value, confidence=confidence
    )


def gate_question(config: DecisionConfig) -> DecisionQuestion:
    """平台攒批门控问题（「要不要回应这批消息」，模板全局一份）。"""
    return DecisionQuestion(
        qid="respond",
        qtype="noul",
        instructions=config.gate_instructions,
        criteria={"true": config.gate_criteria_true, "false": config.gate_criteria_false},
    )


def autorun_question(config: DecisionConfig) -> DecisionQuestion:
    """autorun 到期门控问题（「现在该不该执行这个任务」，模板全局一份）。"""
    return DecisionQuestion(
        qid="execute",
        qtype="noul",
        instructions=config.autorun_instructions,
        criteria={"true": config.autorun_criteria_true, "false": config.autorun_criteria_false},
    )
