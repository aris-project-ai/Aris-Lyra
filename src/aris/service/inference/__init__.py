"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from aris.core.connection.llm.engine import StreamDelta
    from aris.service.types import JsonObject

from aris.core.bus import service


@service
def hardware() -> JsonObject:
    """总线服务 `inference.hardware`：GPU / 磁盘 / CPU 探测（每次现探，不落盘）。"""
    raise NotImplementedError


@service
def scheduler() -> JsonObject:
    """总线服务 `inference.scheduler`：预算 / 已用 / 在内存的模型表。"""
    raise NotImplementedError


@service
def status() -> JsonObject:
    """总线服务 `inference.status`：只读事实（不下载、不安装、不加载模型）。"""
    raise NotImplementedError


@service
def chat(
    model_id: str,
    messages: list[JsonObject],
    *,
    thinking: str | None = None,
    budget_s: float | None = None,
) -> Iterator[StreamDelta]:
    """本地 chat 流式推理（加载 + 推理计入调度预算）。"""
    raise NotImplementedError


__all__ = [
    "chat",
    "hardware",
    "scheduler",
    "status",
]
