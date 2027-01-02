"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.connection.llm.fetch import MissingEntry

from aris.core.bus import service


@service
def list() -> builtins.list[MissingEntry]:
    """列出当前缺失模型记录（只读）。"""
    raise NotImplementedError


__all__ = [
    "list",
]
