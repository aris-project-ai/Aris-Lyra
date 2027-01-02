"""决策子域（§4.12）：决策模型不是 LLM，是独立一类 provider。

协议适配器在 adapters/（systemone / openai_decisions / local），分发在 base；
门控包装 gate、配置 conf。决策没有 fallback 链；失败 / 超时降级到概率 / 规则（调用方负责）。
"""

from .base import DecisionAnswer, DecisionError, DecisionQuestion, decide

__all__ = ["DecisionAnswer", "DecisionError", "DecisionQuestion", "decide"]
