"""跨模块通讯总线（typed bus）：服务契约、事件契约与轻量审计。

路径由声明模块相对 `aris.core.bus` 的 dotted 路径 + 函数名自动派生；
旧字符串 API（call / provide / has_service）已删除。
"""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType

from ._kernel import (
    Event,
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


def _load_contracts() -> None:
    """导入全部契约模块，保证声明清单与模块开关无关（契约模块无业务副作用）。"""
    for info in pkgutil.walk_packages(__path__, prefix=__name__ + "."):
        leaf = info.name.rsplit(".", 1)[-1]
        if leaf.startswith("_") or leaf == "types":
            continue
        mod: ModuleType = importlib.import_module(info.name)
        _ = mod


_load_contracts()

__all__ = [
    "Event",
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
