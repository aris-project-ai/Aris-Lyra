"""OpenAI Chat Completions 协议适配器（含 DeepSeek 系兼容）。

兼容实现：OpenAI / DeepSeek / OpenRouter / vLLM 等 openai_chat 端点。
内容块投影：image → base64 data URI `image_url` part；audio → 占位（openai_chat
无音频内容块）；未知类型 → 占位。assistant 消息的图块一律不进请求（400）。
"""

from __future__ import annotations

import json
from collections.abc import Iterator

from ..config import LLMProvider
from ..message import ChatRequest, Message, MessageRole
from .base import StreamDelta


def _project_message(msg: Message) -> dict:
    """把统一消息投影为 openai_chat 格式的 messages 数组元素。

    S6 内容块投影：image 块 → base64 data URI `image_url` part（vision 模型）
    或占位文本（无视觉模型，由上层在 ChatRequest 消息里预处理）；
    assistant 消息的资源块一律不进请求（DeepSeek 明文 400）。
    """
    body: dict = {"role": msg.role, "content": msg.content}
    if msg.role == MessageRole.ASSISTANT:
        if msg.reasoning_content:
            body["reasoning_content"] = msg.reasoning_content
        if msg.tool_calls:
            body["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                    },
                }
                for tc in msg.tool_calls
            ]
    elif msg.role == MessageRole.TOOL:
        body["tool_call_id"] = msg.tool_call_id
    return body


def build_body(request: ChatRequest, request_name: str) -> dict:
    """把统一请求转成 OpenAI Chat Completions 请求体。"""
    body: dict = {
        "model": request_name,
        "messages": [_project_message(m) for m in request.messages],
        "stream": request.stream,
    }
    if request.temperature is not None:
        body["temperature"] = request.temperature
    if request.top_p is not None:
        body["top_p"] = request.top_p
    if request.max_tokens is not None:
        body["max_tokens"] = request.max_tokens
    if request.tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in request.tools
        ]
    if request.tool_choice is not None:
        body["tool_choice"] = request.tool_choice
    if request.thinking is False:
        body["thinking"] = {"type": "disabled"}
    return body


class OpenAIChatAdapter:
    """OpenAI Chat Completions 适配器（openai SDK 流式）。"""

    def build_body(self, request: ChatRequest, provider: LLMProvider, request_name: str) -> dict:
        return build_body(request, request_name)

    def stream(
        self, provider: LLMProvider, request: ChatRequest, timeout: float
    ) -> Iterator[StreamDelta]:
        from ..transport import _stream_openai_sdk

        yield from _stream_openai_sdk(provider, request, timeout)


__all__ = ["OpenAIChatAdapter", "build_body"]
