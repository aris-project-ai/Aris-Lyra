"""上下文压缩（compact）的可调参数（`<data>/config/compact.toml`）。

归属 **chat** 而非 memory：压缩动作作用于**会话历史**（把真实历史收成一条
`kind=compact` 的 `chat_messages` 行），记忆只是第二个消费者（同时落一份
`memory_entries(kind=compact)`）。配置文件因此独立于 `memory.toml`。

契约见 `docs/process/v1/S10-memory-character.md` §4.21（本文件只放参数，不重复规则）：

- 默认 `mode = "two_tier"`：`ctx > large_context_threshold` 时按 `large_context_target` 压；
  否则按 `small_context_ratio × ctx` 压。
- 任何比例上限 **0.95**，超过视为配置错误（**不静默取默认**；
  按 AGENTS §6「必填配置非法 = 错误处理」）。
- 实际阈值 = `min(配置阈值, 上下文上限 − 最大输出预留)`，且不得等于上下文上限。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from loguru import logger

from ..infra.config_items import Item
from ..infra.toml import config_path

# 比例硬上限：超过这个值等于「压缩完还是满的」，不是可调项
MAX_RATIO = 0.95
# 两档模式的一致性偏差容忍
TIER_DRIFT_WARN = 0.05


class CompactConfigError(ValueError):
    """compact.toml 配置非法（必填项缺失或越界）。"""


@dataclass
class CompactConfig:
    """上下文压缩参数（`compact.toml`）。"""

    mode: Annotated[
        Literal["two_tier", "ratio"], Item(advanced=True, options=("two_tier", "ratio"))
    ] = "two_tier"
    # 两档模式
    large_context_threshold: Annotated[int, Item(advanced=True, min=1024)] = 236_000
    large_context_target: Annotated[int, Item(advanced=True, min=1024)] = 200_000
    small_context_ratio: Annotated[
        float, Item(advanced=True, min=0.0, max=MAX_RATIO, step=0.01)
    ] = 0.85
    # 单档模式
    ratio: Annotated[float, Item(advanced=True, min=0.0, max=MAX_RATIO, step=0.01)] = 0.85
    # 保留尾部原文条数（按对话消息计，不含工具中间轮）
    tail_messages: Annotated[int, Item(advanced=True, min=0, max=20)] = 6
    # 触发阈值要给输出预留空间：实际阈值 = min(配置阈值, 上下文上限 − 本值)
    output_reserve: Annotated[int, Item(advanced=True, min=256)] = 8192


def _warn_tier_drift(config: CompactConfig) -> None:
    """两档参数不自洽时给 warning（不阻断，只在保存/加载时提示）。"""
    if config.mode != "two_tier":
        return
    implied = config.small_context_ratio * config.large_context_threshold
    if not config.large_context_target:
        return
    drift = abs(implied - config.large_context_target) / config.large_context_target
    if drift > TIER_DRIFT_WARN:
        logger.warning(
            f"compact.toml 两档参数不自洽：small_context_ratio × large_context_threshold = "
            f"{implied:.0f}，与 large_context_target = {config.large_context_target} 偏差 "
            f"{drift:.1%}（>{TIER_DRIFT_WARN:.0%}）"
        )


def _validate(config: CompactConfig) -> None:
    """必填项越界直接报错，不静默取默认（AGENTS §6）。"""
    for name in ("small_context_ratio", "ratio"):
        value = getattr(config, name)
        if not 0 < value <= MAX_RATIO:
            raise CompactConfigError(
                f"compact.toml {name} = {value} 非法：必须在 (0, {MAX_RATIO}] 之内"
            )
    if config.mode == "two_tier":
        if config.large_context_threshold <= 0 or config.large_context_target <= 0:
            raise CompactConfigError("compact.toml 两档阈值必须为正整数")
        if config.large_context_target >= config.large_context_threshold:
            raise CompactConfigError(
                "compact.toml large_context_target 必须小于 large_context_threshold，"
                f"当前 {config.large_context_target} >= {config.large_context_threshold}"
            )
    if config.output_reserve <= 0:
        raise CompactConfigError(
            f"compact.toml output_reserve = {config.output_reserve} 非法：必须为正"
        )
    if not 0 <= config.tail_messages <= 20:
        raise CompactConfigError(
            f"compact.toml tail_messages = {config.tail_messages} 越界（0~20）"
        )


_cache: CompactConfig | None = None


def get_compact_config() -> CompactConfig:
    """加载 compact 配置（缓存；非法配置抛 `CompactConfigError`）。"""
    global _cache
    if _cache is not None:
        return _cache
    config = CompactConfig()
    path: Path | None = config_path("compact.toml")
    if path is not None:
        try:
            with path.open("rb") as handle:
                data = tomllib.load(handle)
        except (tomllib.TOMLDecodeError, OSError) as exc:
            logger.warning(f"compact.toml 读取失败，使用默认值：{exc}")
            data = {}
        for key in (
            "mode",
            "large_context_threshold",
            "large_context_target",
            "small_context_ratio",
            "ratio",
            "tail_messages",
            "output_reserve",
        ):
            if key in data:
                setattr(config, key, data[key])
    _validate(config)
    _warn_tier_drift(config)
    _cache = config
    return config


def reset_compact_config() -> None:
    """丢掉缓存（切配置档 / 测试用）。"""
    global _cache
    _cache = None


def effective_threshold(
    config: CompactConfig, *, context_limit: int, max_output_reserve: int
) -> int:
    """实际触发阈值 = min(配置阈值, 上下文上限 − 最大输出预留)。

    契约硬约束（§4.21）：**不得等于上下文上限**——否则永远触发不了
    （撞上限时已经没有空间做压缩调用了）。
    """
    if context_limit <= 0:
        raise CompactConfigError(f"上下文上限必须为正，得到 {context_limit}")
    headroom = max(1, context_limit - max_output_reserve)
    configured = (
        config.large_context_threshold
        if config.mode == "two_tier"
        else int(context_limit * config.ratio)
    )
    threshold = min(configured, headroom)
    # 配置阈值本身不低于上限时，退到留出输出空间的位置，绝不留等于上限
    if threshold >= context_limit:
        threshold = headroom
    return threshold


__all__ = [
    "MAX_RATIO",
    "TIER_DRIFT_WARN",
    "CompactConfig",
    "CompactConfigError",
    "effective_threshold",
    "get_compact_config",
    "reset_compact_config",
]
