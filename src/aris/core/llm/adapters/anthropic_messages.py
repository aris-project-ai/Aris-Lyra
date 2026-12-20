"""Anthropic Messages 协议适配器。

兼容实现：Anthropic 官方 / DeepSeek /anthropic 端点等。
协议差异：
- system 是顶层参数，不进 messages；
- 鉴权用 x-api-key 头（不是 Bearer）；
- 消息 content 是块数组（text / image / document / tool_result / thinking）；
- 流式 SSE 事件：message_start / content_block_start / content_block_delta /
  content_block_stop / message_delta / message_stop；
- assistant 回放保留 thinking / tool_use 块；
- user 块可含 image（source: base64 / url / file）；assistant 块不含 image（400）。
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


def _project_user_content(msg: Message) -> list[dict]:
    """把统一 user 消息投影为 Anthropic content 块数组（v1 只做文本；S6 块投影在 chat 层）。"""
    return [{"type": "text", "text": msg.content}]


def _project_assistant_content(msg: Message) -> list[dict]:
    """assistant 回放：保留 thinking / tool_use 块。"""
    blocks: list[dict] = []
    if msg.reasoning_content:
        blocks.append({"type": "thinking", "thinking": msg.reasoning_content})
    blocks.extend(
        {"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.arguments}
        for tc in msg.tool_calls or []
    )
    if msg.content:
        blocks.append({"type": "text", "text": msg.content})
    return blocks


def build_body(request: ChatRequest, request_name: str) -> dict:
    """把统一请求转成 Anthropic Messages 请求体。"""
    system_text = ""
    messages: list[dict] = []
    for msg in request.messages:
        if msg.role == MessageRole.SYSTEM:
            system_text = msg.content or ""
            continue
        if msg.role == MessageRole.USER:
            messages.append({"role": "user", "content": _project_user_content(msg)})
        elif msg.role == MessageRole.ASSISTANT:
            messages.append({"role": "assistant", "content": _project_assistant_content(msg)})
        elif msg.role == MessageRole.TOOL:
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": msg.tool_call_id,
                            "content": msg.content,
                        }
                    ],
                }
            )
    body: dict = {
        "model": request_name,
        "messages": messages,
        "max_tokens": request.max_tokens or 4096,
        "stream": request.stream,
    }
    if system_text:
        body["system"] = system_text
    return body


class AnthropicAdapter:
    """Anthropic Messages 协议适配器（httpx 流式 SSE）。"""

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

        url = provider.base_url.rstrip("/") + "/v1/messages"
        headers = {
            "x-api-key": _api_key(provider),
            "anthropic-version": "2023-06-01",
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
                reasoning = ""
                reasoning_blocks: list[dict] = []  # Anthropic thinking blocks 原样
                tool_calls: list[dict] = []
                current_block: dict | None = None
                finish_reason: str | None = None
                usage: dict[str, int] = {}
                for line in resp.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    obj = json.loads(payload)
                    block_type = obj.get("type", "")

                    if block_type == "message_start":
                        # Anthropic 的输入 token 在 message_start,输出在 message_delta
                        raw_usage = (obj.get("message") or {}).get("usage") or {}
                        if raw_usage.get("input_tokens") is not None:
                            usage["prompt_tokens"] = int(raw_usage["input_tokens"])
                    elif block_type == "content_block_start":
                        current_block = obj.get("content_block", {})
                    elif block_type == "content_block_delta":
                        delta = obj.get("delta", {})
                        dt = delta.get("type", "")
                        if dt == "text_delta":
                            content += delta.get("text", "")
                            yield StreamDelta(content=delta.get("text", ""))
                        elif dt == "thinking_delta":
                            chunk = delta.get("thinking", "")
                            reasoning += chunk
                            yield StreamDelta(reasoning=chunk)
                        elif dt == "input_json_delta":
                            tc_slot = tool_calls[-1] if tool_calls else None
                            if tc_slot is not None:
                                tc_slot["arguments"] += delta.get("partial_json", "")
                    elif block_type == "content_block_stop":
                        if current_block and current_block.get("type") == "thinking":
                            reasoning_blocks.append({"type": "thinking", "thinking": reasoning})
                        if current_block and current_block.get("type") == "tool_use":
                            args_str = tool_calls[-1].get("arguments", "") if tool_calls else "{}"
                            try:
                                parsed_args = json.loads(args_str) if args_str else {}
                            except json.JSONDecodeError:
                                parsed_args = {}
                            if tool_calls:
                                tool_calls[-1]["input"] = parsed_args
                        current_block = None
                    elif block_type == "message_delta":
                        delta = obj.get("delta", {})
                        stop = delta.get("stop_reason")
                        if stop:
                            finish_reason = stop
                        raw_usage = obj.get("usage") or {}
                        if raw_usage.get("output_tokens") is not None:
                            usage["completion_tokens"] = int(raw_usage["output_tokens"])
                    elif block_type == "message_stop":
                        break

                if usage:
                    usage["total_tokens"] = usage.get("prompt_tokens", 0) + usage.get(
                        "completion_tokens", 0
                    )
                yield StreamDelta(
                    finish_reason=finish_reason or "end_turn",
                    usage=usage or None,
                )
        except LLMError:
            raise
        except httpx.TimeoutException as e:
            raise LLMTimeoutError(f"请求超时 ({timeout}s)", provider_id=provider.id) from e
        except httpx.HTTPError as e:
            raise NetworkError(f"网络错误: {e}", provider_id=provider.id) from e


def _api_key(provider: LLMProvider) -> str:
    """Anthropic 用 x-api-key 头。"""
    import os

    from aris.infra.settings import ensure_config_loaded

    ensure_config_loaded()
    if not provider.api_key_env:
        return "not-needed"  # 本地无鉴权端点(Ollama / LM Studio 等)
    key = os.environ.get(provider.api_key_env)
    if not key:
        raise LLMError(f"未找到 API key：{provider.api_key_env}", provider_id=provider.id)
    return key


__all__ = ["AnthropicAdapter", "build_body"]
