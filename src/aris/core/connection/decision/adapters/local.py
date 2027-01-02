"""本地决策适配器：IPC 经 inference worker（xllamacpp handle_systemone）。

本地走 IPC，不走 HTTP；S5 T10 绑定 spike 后接线。暂占位：v1.0 本地决策模型
未预置推荐，实际接线随 S11 门控落地。
"""

from __future__ import annotations

from aris.core.connection.llm.config import LLMProvider

from ..base import DecisionAnswer, DecisionError, DecisionQuestion


def decide(
    provider: LLMProvider,
    ref: str,
    *,
    state: str | dict,
    questions: list[DecisionQuestion],
    timeout_s: float,
) -> dict[str, DecisionAnswer]:
    """本地决策：IPC 占位，待 S5 T10 绑定 spike 确认后实现。"""
    raise DecisionError("本地决策 IPC 接线待 S5 T10 绑定 spike 确认后实现")
