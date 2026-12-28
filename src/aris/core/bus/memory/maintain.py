"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aris.memory.maintain.extract import ExtractSegment

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def extract(
    cid: str,
    library_id: str,
    messages: Sequence[ExtractSegment | JsonObject],
    *,
    model_id: str,
    previous_summary: str | None = None,
    max_rounds: int | None = None,
    max_events: int | None = None,
) -> JsonObject:
    """总线服务 `memory.maintain.extract`:返回可序列化的结果(不暴露 dataclass)。"""
    raise NotImplementedError


__all__ = [
    "extract",
]
