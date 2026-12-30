"""跨模块通讯总线内核：服务契约、事件契约与轻量审计。

路径由声明模块相对 aris.service 的 dotted 路径 + 函数名自动派生；
契约声明见 src/aris/service/，本包只保留总线原语。
旧字符串 API（call / provide / has_service）已删除。
"""

from __future__ import annotations

from ._kernel import (
    BindingConflict,
    BusError,
    ContractPathError,
    DuplicateContract,
    Event,
    OverrideError,
    Service,
    ServiceInfo,
    ServiceMissing,
    assembled,
    event,
    reset,
    service,
    services,
    set_assembled,
)

__all__ = [
    "BindingConflict",
    "BusError",
    "ContractPathError",
    "DuplicateContract",
    "Event",
    "OverrideError",
    "Service",
    "ServiceInfo",
    "ServiceMissing",
    "assembled",
    "event",
    "reset",
    "service",
    "services",
    "set_assembled",
]
