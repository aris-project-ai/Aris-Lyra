"""core 模块 —— Agent 核心与跨模块通讯总线（CMCB）。

职责：
- bus：跨模块通讯总线 CMCB（服务注册表 + 事件总线 + 审计统计），
  所有模块间通讯统一经 `core.call` / `core.emit` 进出，模块间不直接互相 import。
- llm：LLM 提供方抽象（可插拔）+ 连接编排（fallback / 超时 / 错误处理）。

对外便捷入口（统一前缀 core.）：
- provide / call：服务注册与调用（同步、一对一）
- subscribe / emit：事件订阅与发布（一对多、解耦）
- query_recent / query_summary：审计流水与聚合统计查询
"""

from . import audit, http, tools
from .bus import (
    ServiceMissing,
    call,
    emit,
    has_service,
    provide,
    query_recent,
    query_summary,
    services,
    set_assembled,
    subscribe,
)

__all__ = [
    "ServiceMissing",
    "audit",
    "call",
    "emit",
    "has_service",
    "http",
    "provide",
    "query_recent",
    "query_summary",
    "services",
    "set_assembled",
    "subscribe",
    "tools",
]
