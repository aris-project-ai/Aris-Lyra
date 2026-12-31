"""协议适配器包：按 api_format 分发到具体适配器。"""

from .base import ProtocolAdapter, StreamDelta, get_adapter

__all__ = ["ProtocolAdapter", "StreamDelta", "get_adapter"]
