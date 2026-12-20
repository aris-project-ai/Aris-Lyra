"""请求格式化工具：把统一请求模板翻译成各提供方的请求体。

当前仅实现 chat 格式（OpenAI Chat Completions 兼容）。
后续新增 responses / anthropic 等格式时，在这里加对应函数，
transport 层按 request.format 分发。

归一化边界：内部 Message / ToolCall 是唯一真相，
所有协议差异（arguments 是 JSON 字符串、tool_calls 结构、reasoning_content 回传）
都在这里消化。
"""

from __future__ import annotations

import json

from .message import ChatRequest, Message, MessageRole
from .thinking import THINKING_OFF

# 显式关闭思考的请求体（DeepSeek 系兼容；带 tools 时默认开启思考，导致首字延迟）
_THINKING_DISABLED_BODY = {"type": "disabled"}


def apply_thinking(body: dict, request: ChatRequest) -> None:
    """把思考档位原样写进请求体（§4.3.1：不映射档位，只做原样透传）。

    None / 空串不传（跟提供方默认）；"off" 发各协议通用的关闭体；
    其它档位字符串原样放进 reasoning_effort，由提供商自己解释。
    """
    level = request.thinking
    if not level:
        return
    if level == THINKING_OFF:
        body["thinking"] = _THINKING_DISABLED_BODY.copy()
    else:
        body["reasoning_effort"] = level


def _message_to_openai(msg: Message) -> dict:
    """把一条内部消息翻译成 OpenAI chat 格式。"""
    body: dict = {"role": msg.role, "content": msg.content}
    if msg.role == MessageRole.ASSISTANT:
        # DeepSeek：带 tools 时必须完整回传思考链，否则 400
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


def to_openai_chat_body(request: ChatRequest, request_name: str) -> dict:
    """把统一请求转成 OpenAI Chat Completions 请求体。

    参数:
        request: 统一请求模板。
        request_name: 该提供方下实际请求用的模型名。
    """
    body: dict = {
        "model": request_name,
        "messages": [_message_to_openai(m) for m in request.messages],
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
    if request.stream:
        # 流末尾补一个 usage chunk（OpenAI 兼容接口的标准开关）。
        # 这是「上下文大小三手」的第一手：实测 token 比字符估算准。
        body["stream_options"] = {"include_usage": True}
    apply_thinking(body, request)
    return body
