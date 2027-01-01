"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.tools import ToolSpec

from aris.core.bus import service


@service
def ai_tools() -> list[ToolSpec]:
    raise NotImplementedError


__all__ = [
    "ai_tools",
]
