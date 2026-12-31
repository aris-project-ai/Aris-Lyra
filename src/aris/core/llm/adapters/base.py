"""协议适配器基类：统一流式增量与适配器接口。

每个适配器负责一种 api_format：
- 把统一 ChatRequest 翻译成该协议的请求体（含 S6 内容块投影）；
- 把该协议的流式响应解析成统一 StreamDelta 增量流；
- 思考链按提供方原样收集（reasoning_blocks 不做跨协议转换）。

适配器只做「格式翻译 + 流解析」，不做重试 / fallback / 占位（那是 engine 的职责）。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from ..config import LLMProvider
from ..message import ChatRequest


@dataclass
class StreamDelta:
    """一次流式增量（文本 / 思考链 / 完成事件 / 首字占位）。"""

    content: str = ""
    reasoning: str = ""
    finish_reason: str | None = None
    tool_calls: list | None = None
    stall: bool = False
    model_id: str | None = None
    degraded: bool = False
    reasoning_blocks: list | dict | None = None  # 按提供方原样，不做跨协议转换
    # 本次请求的 token 用量（流末尾由提供方给出；MEMORY §8 的「第一手」）
    usage: dict[str, int] | None = None


@runtime_checkable
class ProtocolAdapter(Protocol):
    """协议适配器协议：build_body + stream。"""

    def build_body(self, request: ChatRequest, provider: LLMProvider, request_name: str) -> dict:
        """把统一请求翻译成该协议的请求体。"""
        ...

    def stream(
        self, provider: LLMProvider, request: ChatRequest, timeout: float
    ) -> Iterator[StreamDelta]:
        """发请求并解析流式响应，产出统一 StreamDelta。"""
        ...


def get_adapter(api_format: str) -> Any:  # 返回具体适配器实例
    """按 api_format 返回对应适配器单例。"""
    from .anthropic_messages import AnthropicAdapter
    from .openai_chat import OpenAIChatAdapter
    from .openai_responses import OpenAIResponsesAdapter

    adapters = {
        "openai_chat": OpenAIChatAdapter(),
        "openai_responses": OpenAIResponsesAdapter(),
        "anthropic_messages": AnthropicAdapter(),
    }
    adapter = adapters.get(api_format)
    if adapter is None:
        raise ValueError(f"不支持的 api_format: {api_format}")
    return adapter


__all__ = ["ProtocolAdapter", "StreamDelta", "get_adapter"]
