"""决策适配器基座：问题 / 答案类型与按 api_format 的分发（§4.12）。

决策模型**不是 LLM**：不生成文本、不调工具、不流式、不 fallback 到 LLM。
输入是组装好的上下文（state）；输出是结构化判定 `{value, probabilities, confidence, score}`。
问题类型映射：bool → noul/predicate；Enum → choice；IntEnum → score。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from aris.core.connection.llm.config import LLMProvider, ProviderConfig, ProviderConfigError
from aris.core.connection.llm.errors import LLMError


@dataclass(frozen=True)
class DecisionQuestion:
    """一个决策问题（Aris 内部统一口径：bool / choice / score）。"""

    qid: str
    qtype: str  # "noul" | "choice" | "score"（systemone 口径）
    instructions: str
    criteria: dict[str, str] = field(default_factory=dict)  # choice 的选项 → 说明


@dataclass(frozen=True)
class DecisionAnswer:
    """归一后的决策答案（§4.12：{value, probabilities, confidence, score}）。"""

    qid: str
    qtype: str
    value: Any = None  # noul → float(prob) / choice → str / score → float
    probabilities: dict[str, float] = field(default_factory=dict)
    confidence: float | None = None
    score: float | None = None


class DecisionError(LLMError):
    """决策调用失败（降级到概率 / 规则，不发报错文案）。"""


def decide(
    providers: ProviderConfig,
    model_ref: str,
    *,
    state: str | dict,
    questions: list[DecisionQuestion],
    timeout_s: float = 60.0,
) -> dict[str, DecisionAnswer]:
    """调决策模型，返回 {qid: DecisionAnswer}（§4.12：无 fallback 链，失败抛异常）。

    state 支持字符串或结构化对象（协议两者都收）；openai_decisions 的
    `input` 是字符串，dict 会序列化成 JSON 文本。
    """
    try:
        provider, _model = providers.resolve(model_ref)
    except ProviderConfigError as e:
        raise DecisionError(str(e)) from e

    decider = get_decider(provider)
    return decider(provider, model_ref, state=state, questions=questions, timeout_s=timeout_s)


def get_decider(provider: LLMProvider) -> Callable[..., dict[str, DecisionAnswer]]:
    """按 provider 的 api_format / origin 返回决策函数（adapters/ 懒分发）。"""
    fmt = provider.api_format.value
    if fmt == "systemone":
        from .adapters.systemone import decide as systemone_decide

        return systemone_decide
    if fmt == "openai_decisions":
        from .adapters.openai_decisions import decide as openai_decisions_decide

        return openai_decisions_decide
    if provider.origin == "local":
        from .adapters.local import decide as local_decide

        return local_decide
    raise DecisionError(f"provider {provider.id} 的 api_format 不支持决策")


def api_key(provider: LLMProvider) -> str:
    """决策模型 API key（`[llm.<provider_id>] api_key`）；没配置按无鉴权处理。"""
    from aris.infra.settings import secret

    return secret("llm", provider.id, "api_key") or "not-needed"
