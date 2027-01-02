"""统一消息模板。

所有 LLM 请求都用这套内部消息结构表达，不直接依赖具体提供方的字段格式。
格式化工具（formatters.py）负责把内部消息翻译成各提供方（chat / responses 等）的请求体。

工具调用归一化（对齐 `docs/process/v1/S7-llm-connection.md`）：
- 工具定义 → ToolDefinition（{name, description, parameters}）
- 模型返回 → ToolCall（{id, name, arguments(dict)}，arguments 已归一化为 dict）
- 结果回传 → Message(role="tool")，翻译层再按提供方转 role:"tool" / tool_result
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .content import ContentBlock


class MessageRole(StrEnum):
    """统一消息角色（OpenAI chat 兼容）。"""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ApiFormat(StrEnum):
    """请求协议族（provider 层决定；本地投影为 local，仅内部使用）。"""

    CHAT = "openai_chat"
    RESPONSES = "openai_responses"
    ANTHROPIC = "anthropic_messages"
    SYSTEMONE = "systemone"
    OPENAI_DECISIONS = "openai_decisions"
    OPENAI_LIVE = "openai_live"  # 全双工：v1.x 支持，v1.0 加载器直接拒绝
    LOCAL = "local"  # 本地推理投影；不写进 providers.toml


class FinishReason(StrEnum):
    """流结束原因（协议透传；目前只判断 tool_calls）。"""

    TOOL_CALLS = "tool_calls"


@dataclass
class ToolCall:
    """模型发起的一次工具调用（内部统一形态）。

    arguments 已归一化为 dict（协议里通常是 JSON 字符串，翻译层负责解析）。
    """

    id: str
    name: str
    arguments: dict


@dataclass
class ToolDefinition:
    """一个可用工具的说明书（给 LLM 看的 schema）。

    parameters 是 JSON Schema（dict 透传，保持灵活）。
    不绑定执行函数——engine 不感知工具，执行逻辑在 behavior.registry。
    """

    name: str
    description: str
    parameters: dict


@dataclass
class Message:
    """一条统一消息。

    role: MessageRole（system / user / assistant / tool）。
    - assistant 纯工具调用轮 content 为 None（内容在 tool_calls）
    - role=TOOL 的结果消息带 tool_call_id 回填
    - reasoning_content 是思考链（DeepSeek：请求带 tools 时必须完整回传，
      否则返回 400，见 `docs/process/v1/S7-llm-connection.md`）
    - blocks 是资源块数组（S6 正典 schema，见 `core.connection.llm.content`）；None = 纯文本消息，
      文本真值仍在 content
    """

    role: str
    content: str | None
    reasoning_content: str | None = None
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    blocks: list[ContentBlock] | None = None


@dataclass
class ChatRequest:
    """统一请求模板。

    format 标记请求格式（ApiFormat，当前仅 "chat"），格式化工具据此选择翻译方案。
    model_id 是统一模型 id（跨提供方共享），由 fallback 逻辑解析到具体提供方的请求名。
    thinking：思考档位（§4.3.1，原样透传、不做映射）。None 不传（跟提供方默认）；
    "off" 表示显式关闭（模型 thinking.off_supported 为假时忽略）；其它字符串是该提供方的
    原样档位名（如 "low" / "high" / "max"），原样发给提供商。
    """

    model_id: str
    messages: list[Message]
    format: str = ApiFormat.CHAT
    stream: bool = True
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    tools: list[ToolDefinition] | None = None
    tool_choice: str | dict | None = None
    thinking: str | None = None  # 档位字符串；None = 不传，跟提供方默认（§4.3.1）


def plain_chat(model_id: str, text: str, system: str | None = None) -> ChatRequest:
    """便捷构造：单轮纯文本对话请求。"""
    messages: list[Message] = []
    if system:
        messages.append(Message(role=MessageRole.SYSTEM, content=system))
    messages.append(Message(role=MessageRole.USER, content=text))
    return ChatRequest(model_id=model_id, messages=messages)
