"""后端适配器接口（S5 §3「子包」/ §4「模型目录与下载」）。

每个后端声明三件事：**能跑什么格式**、**要装什么包**、**怎么在 worker 里加载**。
加载实现放各后端的 `worker_side.py`（跑在 worker venv 里），主进程只认接口。

v1 只支持内置后端（S5 §3「v1 不做用户自带后端」）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

# 模型能力（S5 §4「能力来源」）：双工 v1.x 才用，v1.0 只实现前三个
CAPABILITIES: tuple[str, ...] = (
    "chat",
    "embedding",
    "decision",
    "full_duplex",  # v1.x
    "tools",
    "vision",
    "audio",
)

# artifact 格式（S5 §4「四层」）：决定能被哪些后端加载
FORMATS: tuple[str, ...] = ("gguf", "safetensors", "onnx")


class BackendError(RuntimeError):
    """后端层错误：`code` 落在 `model.*` / `device.*` 命名空间。"""

    code = "model.error"

    def __init__(self, message: str, *, code: str | None = None, retryable: bool = False) -> None:
        if code is not None:
            self.code = code
        self.retryable = retryable
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class BackendRequirements:
    """一个后端要装什么、能跑什么。"""

    # 要装的 pip 包（**只约束主版本范围**，见 DEPENDENCIES.md）
    packages: tuple[str, ...]
    # 装完要能 import 的顶层模块名（自检用）
    imports: tuple[str, ...]
    # 支持的 artifact 格式
    formats: tuple[str, ...] = ("gguf",)
    # 该后端本身能提供的能力（与具体模型无关）
    capabilities: tuple[str, ...] = ("chat",)
    # 变体 → 额外 wheel 索引（CPU 变体不需要）
    extra_index: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class InferenceBackend(Protocol):
    """后端适配器协议：主进程侧只认这个。"""

    name: str

    @property
    def requirements(self) -> BackendRequirements: ...

    def supports(self, fmt: str) -> bool:
        """该后端能否加载这个格式的 artifact。"""
        ...


__all__ = [
    "CAPABILITIES",
    "FORMATS",
    "BackendError",
    "BackendRequirements",
    "InferenceBackend",
]
