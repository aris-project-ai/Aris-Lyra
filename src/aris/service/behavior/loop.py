"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from aris.behavior.loop import LoopEvent, ShouldStop
    from aris.core.connection.llm.message import Message
    from aris.core.tools import ToolContext

from aris.core.bus import service


@service
def run(
    messages: list[Message],
    *,
    model_id: str,
    thinking: str | None = None,
    should_stop: ShouldStop | None = None,
    tools_enabled: bool = True,
    tool_context: ToolContext | None = None,
    error_text: str | None = None,
    maintenance: bool = False,
    max_rounds: int | None = None,
) -> Iterator[LoopEvent]:
    raise NotImplementedError


__all__ = [
    "run",
]
