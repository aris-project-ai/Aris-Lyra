"""OpenAI Responses 协议适配器。

兼容实现：OpenAI /v1/responses 端点（含 DeepSeek Responses 兼容端点）。
流式 SSE 事件类型（response.* 系列）。
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import httpx

from ..config import DEFAULT_CONNECT_TIMEOUT, LLMProvider
from ..errors import (
    LLMError,
    LLMTimeoutError,
    NetworkError,
    classify_http_status,
)
from ..message import ChatRequest, Message, MessageRole
from .base import StreamDelta


def _project_message(msg: Message) -> dict:
    """把统一消息投影为 Responses API 的 input item。"""
    role = msg.role
    if role == MessageRole.SYSTEM:
        role = "system"
    parts: list[dict] = [{"type": "input_text", "text": msg.content or ""}]
    return {"role": role, "content": parts}


def build_body(request: ChatRequest, request_name: str) -> dict:
    """把统一请求转成 Responses API 请求体。"""
    system_text = ""
    input_items: list[dict] = []
    for msg in request.messages:
        if msg.role == MessageRole.SYSTEM:
            system_text = msg.content or ""
            continue
        input_items.append(_project_message(msg))
    body: dict = {
        "model": request_name,
        "input": input_items,
        "stream": request.stream,
    }
    if system_text:
        body["instructions"] = system_text
    return body


class OpenAIResponsesAdapter:
    """OpenAI Responses 协议适配器（httpx 流式 SSE）。"""

    def build_body(self, request: ChatRequest, provider: LLMProvider, request_name: str) -> dict:
        return build_body(request, request_name)

    def stream(
        self, provider: LLMProvider, request: ChatRequest, timeout: float
    ) -> Iterator[StreamDelta]:
        _, mid = request.model_id.split("/", 1)
        model = provider.get_model(mid)
        if model is None:
            raise LLMError(
                f"提供方 {provider.id} 不支持模型 {request.model_id}",
                provider_id=provider.id,
            )

        url = provider.base_url.rstrip("/") + "/responses"
        headers = {
            "Authorization": "Bearer " + _api_key(provider),
            "Content-Type": "application/json",
        }
        body = build_body(request, model.request_name)

        try:
            http_timeout = httpx.Timeout(timeout, connect=DEFAULT_CONNECT_TIMEOUT)
            with httpx.stream(
                "POST", url, json=body, headers=headers, timeout=http_timeout
            ) as resp:
                if resp.status_code >= 400:
                    detail = resp.read().decode("utf-8", errors="replace")
                    raise classify_http_status(resp.status_code, provider.id, detail)
                content = ""
                finish_reason: str | None = None
                usage: dict[str, int] | None = None
                for line in resp.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    obj = json.loads(payload)
                    event_type = obj.get("type", "")

                    if event_type == "response.output_text.delta":
                        chunk = obj.get("delta", "")
                        content += chunk
                        yield StreamDelta(content=chunk)
                    elif event_type == "response.completed":
                        finish_reason = "stop"
                        raw_usage = (obj.get("response") or {}).get("usage") or {}
                        if raw_usage:
                            usage = {
                                "prompt_tokens": int(raw_usage.get("input_tokens", 0)),
                                "completion_tokens": int(raw_usage.get("output_tokens", 0)),
                                "total_tokens": int(raw_usage.get("total_tokens", 0)),
                            }
                        break

                yield StreamDelta(finish_reason=finish_reason or "stop", usage=usage)
        except LLMError:
            raise
        except httpx.TimeoutException as e:
            raise LLMTimeoutError(f"请求超时 ({timeout}s)", provider_id=provider.id) from e
        except httpx.HTTPError as e:
            raise NetworkError(f"网络错误: {e}", provider_id=provider.id) from e


def _api_key(provider: LLMProvider) -> str:
    import os

    from aris.infra.settings import ensure_config_loaded

    ensure_config_loaded()
    if not provider.api_key_env:
        return "not-needed"  # 本地无鉴权端点(Ollama / LM Studio 等)
    key = os.environ.get(provider.api_key_env)
    if not key:
        raise LLMError(
            f"未找到 API key，请设置 {provider.api_key_env}",
            provider_id=provider.id,
        )
    return key


__all__ = ["OpenAIResponsesAdapter", "build_body"]
