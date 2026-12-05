"""type → 适配器工厂（惰性 import：没启用 Matrix 就不 import nio）。"""

from __future__ import annotations

from typing import Any

from .contract import Adapter


def create_adapter(account: Any) -> Adapter:
    """按账号 type 创建适配器实例（未知 type = 配置错误）。"""
    acc_type = getattr(account, "type", "")
    if acc_type == "matrix":
        from .adapters.matrix import ADAPTER

        return ADAPTER(account)
    raise ValueError(f"未知平台类型：{acc_type}")


__all__ = ["create_adapter"]
