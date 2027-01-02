"""OpenAI /v1/decisions 决策适配器（HTTP POST，Bearer auth）。"""

from __future__ import annotations

import json
from typing import Any

import httpx

from aris.core.connection.llm.config import LLMProvider
from aris.core.connection.llm.errors import LLMTimeoutError, NetworkError, classify_http_status

from ..base import DecisionAnswer, DecisionQuestion, api_key


def decide(
    provider: LLMProvider,
    ref: str,
    *,
    state: str | dict,
    questions: list[DecisionQuestion],
    timeout_s: float,
) -> dict[str, DecisionAnswer]:
    """OpenAI /v1/decisions：input + questions → answers 数组（input 是字符串）。"""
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
        "input": json.dumps(state, ensure_ascii=False) if isinstance(state, dict) else state,
        "questions": questions_body,
    }
    url = provider.base_url.rstrip("/") + "/decisions"
    headers = {
        "Authorization": "Bearer " + api_key(provider),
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
