"""C 类：模型会不会按提示词发起工具调用（依赖模型 function calling 基础能力）。"""

from __future__ import annotations

import pytest

from aris.core.connection.llm.message import ChatRequest, Message, MessageRole, ToolDefinition
from aris.core.connection.llm.transport import stream_chat
from support.live import live_model


@pytest.mark.live
def test_model_emits_tool_call() -> None:
    """给一个明确需要调用工具的问题，模型应当产出 tool_calls 而不是纯文本。"""
    from aris.core.connection.llm.config import load_providers
    from aris.infra.settings import get_settings

    providers = load_providers(get_settings().llm_providers_file)
    ref = live_model()
    pid = ref.split("/", 1)[0]
    provider = next(p for p in providers.providers if p.id == pid)

    request = ChatRequest(
        model_id=ref,
        messages=[
            Message(
                role=MessageRole.USER,
                content="用工具查一下现在几点。必须调用 get_current_time 工具，不要直接回答。",
            )
        ],
        tools=[
            ToolDefinition(
                name="get_current_time",
                description="获取当前日期和时间",
                parameters={"type": "object", "properties": {}},
            )
        ],
    )

    calls = []
    for delta in stream_chat(provider, request, timeout=300):
        if delta.finish_reason and delta.tool_calls:
            calls = delta.tool_calls

    assert calls, "模型没有发起工具调用：可能是提示词不够明确，或该模型不支持 function calling"
    assert calls[0].name == "get_current_time"


@pytest.mark.live
def test_model_returns_plain_text_when_no_tool_needed() -> None:
    """不需要工具时不应乱调工具（防止「见工具就调」）。"""
    from aris.core.connection.llm.config import load_providers
    from aris.infra.settings import get_settings

    providers = load_providers(get_settings().llm_providers_file)
    ref = live_model()
    pid = ref.split("/", 1)[0]
    provider = next(p for p in providers.providers if p.id == pid)

    request = ChatRequest(
        model_id=ref,
        messages=[Message(role=MessageRole.USER, content="1+1 等于几？直接回答数字。")],
        tools=[
            ToolDefinition(
                name="get_current_time",
                description="获取当前日期和时间",
                parameters={"type": "object", "properties": {}},
            )
        ],
    )

    text = ""
    calls = []
    for delta in stream_chat(provider, request, timeout=300):
        text += delta.content or ""
        if delta.finish_reason and delta.tool_calls:
            calls = delta.tool_calls

    assert not calls, "不需要工具的简单问题却发起了工具调用"
    assert "2" in text or "二" in text
