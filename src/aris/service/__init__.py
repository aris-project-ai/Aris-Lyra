"""服务与事件契约声明树（路径自动派生）。

模块路径 + 函数名自动等于服务路径，例如 aris.service.memory.entries.search
对应 memory.entries.search。导入本包即加载全部契约声明，与模块开关无关；
契约模块只定义类型与装饰器，没有任何注册、连接或文件副作用。
"""

from __future__ import annotations

import importlib
import pkgutil
import sys
from types import ModuleType


def _load_contracts() -> None:
    """导入全部契约模块，保证声明清单与模块开关无关；坏契约统一收集后抛出。"""
    errors: list[str] = []

    def _onerror(name: str) -> None:
        exc = sys.exc_info()[1]
        errors.append(f"扫描契约模块 {name} 失败：{exc!r}")

    for info in pkgutil.walk_packages(__path__, prefix=__name__ + ".", onerror=_onerror):
        leaf = info.name.rsplit(".", 1)[-1]
        if leaf.startswith("_") or leaf == "types":
            continue
        try:
            mod: ModuleType = importlib.import_module(info.name)
        except Exception as exc:  # noqa: BLE001 —— 汇总全部坏契约后统一抛出
            errors.append(f"导入契约模块 {info.name} 失败：{exc!r}")
            continue
        _ = mod

    if errors:
        raise ImportError("契约声明加载失败：\n" + "\n".join(errors))


_load_contracts()
