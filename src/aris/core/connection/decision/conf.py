"""决策模型配置（`data/config/decision.toml`，§4.12）。

决策模型不是 LLM：配置也独立成文件，不进 `providers.toml` / `chat.toml`。
扁平键，代码内默认值兜底；`mode` 默认 `off`——任何功能不得以「存在决策模型」为前提。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from aris.infra.config_items import Item
from aris.infra.toml import load_config

# 设置页 condition：mode 常显，其余项在 mode=dedicated 时才出现（§4.12）
_WHEN_DEDICATED = Item(condition={"key": "decision.mode", "equals": "dedicated"})


class DecisionMode(StrEnum):
    """决策模型开关：off = 不用；dedicated = 走独立 decision provider。"""

    OFF = "off"
    DEDICATED = "dedicated"


# 问题模板默认值（全局一份；「说不说」的人格差异由 state 里的人设承载，不搞角色级模板）
_GATE_INSTRUCTIONS = "基于给出的人设与最近对话，判断这个角色此刻是否应该主动回应这批消息。"
_GATE_CRITERIA_TRUE = (
    "应该回应：消息直接涉及角色、点名或问到角色、是角色会自然想接话的话题，或持续沉默会显得失礼。"
)
_GATE_CRITERIA_FALSE = (
    "不应该回应：纯闲聊且角色插话会很突兀、消息与角色无关，或刚回应过同类内容不必重复。"
)
_AUTORUN_INSTRUCTIONS = "基于给出的人设、最近对话与到期任务，判断角色现在是否适合执行这个任务。"
_AUTORUN_CRITERIA_TRUE = (
    "适合执行：任务时机合适、内容与当前对话或时间背景契合，执行不会打扰正在进行的交流。"
)
_AUTORUN_CRITERIA_FALSE = (
    "不适合执行：时机不合适（如深夜或正在密集对话）、任务与当前情境冲突，或执行会显得机械突兀。"
)


@dataclass
class DecisionConfig:
    """决策模型可调参数（data/config/decision.toml）。"""

    mode: DecisionMode = DecisionMode.OFF
    # provider/model 引用；空 = 没配（各调用方降级）
    model: Annotated[str, _WHEN_DEDICATED] = ""
    # 本地小模型冷启动可能 70+ 秒，默认给足（d1 实测冷启动 73.5s、热调用 0.78s）
    timeout_seconds: Annotated[float, _WHEN_DEDICATED] = 120.0
    # boolean（noul）放行阈值：概率 ≥ 阈值判「说 / 执行」
    answer_threshold: Annotated[float, _WHEN_DEDICATED] = 0.7
    # choice / score 的置信度阈值；不足按概率 / 规则降级
    confidence_threshold: Annotated[float, _WHEN_DEDICATED] = 0.7
    # 决策环形缓冲：每聊天最近 N 条逐字消息（重启即丢，§4.4 / §4.12）
    history_size: Annotated[int, _WHEN_DEDICATED] = 20
    # 攒批判定：最后一条之后静默 N 秒就判（期间每来一条重新计时）
    batch_window: Annotated[float, _WHEN_DEDICATED] = 2.0
    # 攒批判定：攒满 N 条立刻判；与 batch_window 先到先判
    batch_max: Annotated[int, _WHEN_DEDICATED] = 8
    # 节流（成本保险，非行为约束）：同一聊天两次决策最小间隔（秒）
    min_interval: Annotated[float, _WHEN_DEDICATED] = 5.0
    # 节流：每聊天每分钟决策上限
    max_per_minute: Annotated[int, _WHEN_DEDICATED] = 6
    # 决策 state 里人设（prompt.md）的截断字符数；0 = 不截断
    persona_max_chars: Annotated[int, _WHEN_DEDICATED] = 0
    # 问题模板（全局一份）：平台攒批「要不要回应」与 autorun「该不该执行」两套
    gate_instructions: Annotated[str, _WHEN_DEDICATED] = _GATE_INSTRUCTIONS
    gate_criteria_true: Annotated[str, _WHEN_DEDICATED] = _GATE_CRITERIA_TRUE
    gate_criteria_false: Annotated[str, _WHEN_DEDICATED] = _GATE_CRITERIA_FALSE
    autorun_instructions: Annotated[str, _WHEN_DEDICATED] = _AUTORUN_INSTRUCTIONS
    autorun_criteria_true: Annotated[str, _WHEN_DEDICATED] = _AUTORUN_CRITERIA_TRUE
    autorun_criteria_false: Annotated[str, _WHEN_DEDICATED] = _AUTORUN_CRITERIA_FALSE


_decision_config: DecisionConfig | None = None


def get_decision_config() -> DecisionConfig:
    """加载决策配置（模块级单例；seed / 用户文件缺失时用代码默认值）。"""
    global _decision_config
    if _decision_config is None:
        from loguru import logger

        loaded = load_config(DecisionConfig(), "decision.toml")
        if isinstance(loaded.mode, str):
            try:
                loaded.mode = DecisionMode(loaded.mode)
            except ValueError:
                logger.error(f"decision.toml 的 mode 非法（{loaded.mode!r}）：决策功能不可用")
                loaded.mode = DecisionMode.OFF
        _decision_config = loaded
    return _decision_config


def reset_decision_config() -> None:
    """丢掉缓存（测试用）。"""
    global _decision_config
    _decision_config = None
