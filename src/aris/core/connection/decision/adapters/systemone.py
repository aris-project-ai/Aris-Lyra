"""TypeSafe /v1/systemone 决策适配器（HTTP POST，Bearer auth）。"""

from __future__ import annotations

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
