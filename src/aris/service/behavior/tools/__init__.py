"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.tools import ToolContext, ToolResult
    from aris.service.types import JsonObject

from aris.core.bus import service


@service
def execute(
    name: str,
    arguments: JsonObject,
    *,
    context: ToolContext | str | None = None,
    tool_timeout_s: int = 120,
    tool_result_max_chars: int = 20000,
) -> ToolResult:
    raise NotImplementedError


__all__ = [
    "execute",
]
