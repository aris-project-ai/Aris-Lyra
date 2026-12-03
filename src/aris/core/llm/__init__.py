"""llm 子包 —— LLM 统一连接出入口。

对外暴露：
- load_providers：从 data/config/providers.toml 加载提供方配置
- LLMEngine：多提供方 fallback + 超时预算 + 错误处理
- ChatRequest / Message：统一请求模板
- plain_chat：便捷构造单轮对话请求
"""

from .config import (
    LLMModel,
    LLMProvider,
    ProviderConfig,
    ProviderConfigError,
    TransportKind,
    load_providers,
)
from .content import (
    AudioBlock,
    ContentBlock,
    ContentBlockError,
    FileBlock,
    ImageBlock,
    UnknownBlock,
    block_from_dict,
    blocks_from_json,
    blocks_to_json,
)
from .engine import LLMEngine
from .message import (
    ApiFormat,
    ChatRequest,
    FinishReason,
    Message,
    MessageRole,
    ToolCall,
    ToolDefinition,
    plain_chat,
)

__all__ = [
    "ApiFormat",
    "AudioBlock",
    "ChatRequest",
    "ContentBlock",
    "ContentBlockError",
    "FileBlock",
    "FinishReason",
    "ImageBlock",
    "LLMEngine",
    "LLMModel",
    "LLMProvider",
    "Message",
    "MessageRole",
    "ProviderConfig",
    "ProviderConfigError",
    "ToolCall",
    "ToolDefinition",
    "TransportKind",
    "UnknownBlock",
    "block_from_dict",
    "blocks_from_json",
    "blocks_to_json",
    "load_providers",
    "plain_chat",
]
