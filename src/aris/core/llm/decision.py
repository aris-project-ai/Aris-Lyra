"""决策适配器：systemone / openai_decisions / local 三种来源归一（§4.12）。

决策模型**不是 LLM**：不生成文本、不调工具、不流式、不 fallback 到 LLM。
输入是组装好的上下文（state）；输出是结构化判定 `{value, probabilities, confidence, score}`。
问题类型映射：bool → noul/predicate；Enum → choice；IntEnum → score。

三种来源：
- systemone：TypeSafe 托管 /v1/systemone（HTTP POST，Bearer auth）
- openai_decisions：OpenAI /v1/decisions（HTTP POST，Bearer auth）
- local：Aris 托管本地决策模型（IPC，经 inference worker）

决策没有 fallback 链；失败 / 超时降级到概率 / 规则（调用方负责）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from .config import LLMProvider, ProviderConfig, ProviderConfigError
from .errors import LLMError, LLMTimeoutError, NetworkError, classify_http_status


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
    state: str,
    questions: list[DecisionQuestion],
    timeout_s: float = 2.0,
) -> dict[str, DecisionAnswer]:
    """调决策模型，返回 {qid: DecisionAnswer}（§4.12：无 fallback 链，失败抛异常）。"""
    try:
        provider, _model = providers.resolve(model_ref)
    except ProviderConfigError as e:
        raise DecisionError(str(e)) from e

    if provider.api_format.value == "systemone":
        return _systemone_decide(provider, model_ref, state, questions, timeout_s)
    if provider.api_format.value == "openai_decisions":
        return _openai_decisions_decide(provider, model_ref, state, questions, timeout_s)
    if provider.origin == "local":
        return _local_decide(provider, model_ref, state, questions, timeout_s)
    raise DecisionError(f"provider {provider.id} 的 api_format 不支持决策")


# ---- TypeSafe SystemOne 适配 ----


def _systemone_decide(
    provider: LLMProvider,
    ref: str,
    state: str,
    questions: list[DecisionQuestion],
    timeout_s: float,
) -> dict[str, DecisionAnswer]:
    """TypeSafe /v1/systemone：state + questions → answers + probabilities。"""
    _, mid = ref.split("/", 1)
    model = provider.get_model(mid)
    request_name = model.request_name if model else mid

    questions_body: dict[str, dict] = {}
    for q in questions:
        entry: dict[str, Any] = {"type": q.qtype, "instructions": q.instructions}
        if q.criteria:
            entry["criteria"] = q.criteria
        questions_body[q.qid] = entry

    body: dict[str, Any] = {
        "model": request_name,
        "state": state,
        "questions": questions_body,
    }
    url = provider.base_url.rstrip("/") + "/v1/systemone"
    headers = {
        "Authorization": "Bearer " + _api_key(provider),
        "Content-Type": "application/json",
    }

    try:
        http_timeout = httpx.Timeout(timeout_s, connect=2.0)
        resp = httpx.post(url, json=body, headers=headers, timeout=http_timeout)
        if resp.status_code >= 400:
            detail = resp.text[:200]
            raise classify_http_status(resp.status_code, provider.id, detail)
        data = resp.json()
    except httpx.TimeoutException as e:
        raise LLMTimeoutError(f"决策超时 ({timeout_s}s)", provider_id=provider.id) from e
    except httpx.HTTPError as e:
        raise NetworkError(f"决策网络错误: {e}", provider_id=provider.id) from e

    answers_raw = data.get("answers", {})
    results: dict[str, DecisionAnswer] = {}
    for qid, ans in answers_raw.items():
        ans_type = ans.get("type", "")
        if ans_type == "noul":
            results[qid] = DecisionAnswer(
                qid=qid,
                qtype=ans_type,
                value=ans.get("noul", 0.0),
            )
        elif ans_type == "choice":
            results[qid] = DecisionAnswer(
                qid=qid,
                qtype=ans_type,
                value=ans.get("choice", ""),
                probabilities=ans.get("probabilities", {}),
                confidence=ans.get("confidence"),
            )
        elif ans_type == "score":
            results[qid] = DecisionAnswer(
                qid=qid,
                qtype=ans_type,
                score=ans.get("score", 0.0),
            )
    return results


def _openai_decisions_decide(
    provider: LLMProvider,
    ref: str,
    state: str,
    questions: list[DecisionQuestion],
    timeout_s: float,
) -> dict[str, DecisionAnswer]:
    """OpenAI /v1/decisions：input + questions → answers 数组。"""
    _, mid = ref.split("/", 1)
    model = provider.get_model(mid)
    request_name = model.request_name if model else mid

    questions_body = [
        {
            "type": q.qtype.replace("noul", "predicate"),
            "name": q.qid,
            "instructions": q.instructions,
        }
        for q in questions
    ]
    body: dict[str, Any] = {
        "model": request_name,
        "input": state,
        "questions": questions_body,
    }
    url = provider.base_url.rstrip("/") + "/decisions"
    headers = {
        "Authorization": "Bearer " + _api_key(provider),
        "Content-Type": "application/json",
    }

    try:
        http_timeout = httpx.Timeout(timeout_s, connect=2.0)
        resp = httpx.post(url, json=body, headers=headers, timeout=http_timeout)
        if resp.status_code >= 400:
            detail = resp.text[:200]
            raise classify_http_status(resp.status_code, provider.id, detail)
        data = resp.json()
    except httpx.TimeoutException as e:
        raise LLMTimeoutError(f"决策超时 ({timeout_s}s)", provider_id=provider.id) from e
    except httpx.HTTPError as e:
        raise NetworkError(f"决策网络错误: {e}", provider_id=provider.id) from e

    results: dict[str, DecisionAnswer] = {}
    for ans in data.get("answers", []):
        name = ans.get("name", "")
        ans_type = ans.get("type", "")
        if ans_type == "predicate":
            results[name] = DecisionAnswer(
                qid=name,
                qtype="noul",
                value=ans.get("value", 0.0),
            )
        elif ans_type == "choice":
            results[name] = DecisionAnswer(
                qid=name,
                qtype="choice",
                value=ans.get("value", ""),
                probabilities=ans.get("probabilities", {}),
                confidence=ans.get("confidence"),
            )
        elif ans_type == "score":
            results[name] = DecisionAnswer(
                qid=name,
                qtype="score",
                score=ans.get("score", 0.0),
            )
    return results


def _local_decide(
    provider: LLMProvider,
    ref: str,
    state: str,
    questions: list[DecisionQuestion],
    timeout_s: float,
) -> dict[str, DecisionAnswer]:
    """本地决策：IPC 经 inference worker（xllamacpp handle_systemone）。"""
    # 本地走 IPC，不走 HTTP；S5 T10 绑定 spike 后接线
    # 暂占位：v1.0 本地决策模型未预置推荐，实际接线随 S11 门控落地
    raise DecisionError("本地决策 IPC 接线待 S5 T10 绑定 spike 确认后实现")


def _api_key(provider: LLMProvider) -> str:
    """从环境变量读 API key（空 `api_key_env` = 无鉴权端点，如本地 Ollama）。"""
    import os

    from aris.infra.settings import ensure_config_loaded

    ensure_config_loaded()
    if not provider.api_key_env:
        return "not-needed"  # 本地端点不校验鉴权
    key = os.environ.get(provider.api_key_env)
    if not key:
        raise LLMError(
            f"未找到 API key，请设置 {provider.api_key_env}",
            provider_id=provider.id,
        )
    return key


__all__ = [
    "DecisionAnswer",
    "DecisionError",
    "DecisionQuestion",
    "decide",
]
