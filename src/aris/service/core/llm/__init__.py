"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from aris.core.connection.llm.adapters.base import StreamDelta
    from aris.core.connection.llm.message import ChatRequest

from aris.core.bus import service


@service
def deltas(request: ChatRequest, *, error_text: str | None = None) -> Iterator[StreamDelta]:
    raise NotImplementedError


@service
def stream(request: ChatRequest, *, error_text: str | None = None) -> Iterator[str]:
    raise NotImplementedError


__all__ = [
    "deltas",
    "stream",
]
