"""memory 读路径：检索五步 + 注入四块。

T7 只落 `retrieve`；`inject` 归 T8，不提前实现。
"""

from __future__ import annotations

from .retrieve import RetrievedItem, retrieve

__all__ = ["RetrievedItem", "retrieve"]
