"""memory 读路径：检索五步 + 注入四块。

`retrieve` 归 T7，`inject` 归 T8。
"""

from __future__ import annotations

from .inject import build_inject_text
from .retrieve import RetrievedItem, retrieve

__all__ = ["RetrievedItem", "build_inject_text", "retrieve"]
