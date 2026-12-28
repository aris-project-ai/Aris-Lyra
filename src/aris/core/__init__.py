"""core 模块 —— Agent 核心与跨模块通讯总线。

职责：
- bus：类型化跨模块通讯总线（服务契约 + 事件契约 + 轻量审计），
  模块之间不直接互相 import，跨模块调用与通知都经契约对象进出。
- llm：LLM 提供方抽象（可插拔）+ 连接编排（fallback / 超时 / 错误处理）。

契约声明在 `aris.core.bus` 下的模块树；路径由模块路径 + 函数名自动派生，
调用方直接 import 契约对象。旧字符串 API 已删除。
"""

from . import audit, bus, http, tools
from .bus import Event, Service, ServiceInfo, ServiceMissing

__all__ = [
    "Event",
    "Service",
    "ServiceInfo",
    "ServiceMissing",
    "audit",
    "bus",
    "http",
    "tools",
]
