"""权重与衰减：`MEMORY.md` §4 / §5.2 的纯函数实现。

**这个文件没有任何 I/O**：不连库、不读配置、不看当前时间（`now` 一律由调用方传）。
理由：衰减是「阶段式 vs 平滑曲线」最容易做错、也最好测的一块——纯函数能把它钉死，
然后 full / lite 两个后端各自去调同一份实现。

## 连续曲线，不是台阶

    w_eff = weight × 0.5^(Δt / H)

`weight` 是**基准值**（只由预设 / 晋升 / 手动调整改，永不因衰减变小）；
`w_eff` 是**惰性算出来的有效分**，不落库——漏算多久都不影响正确性，改 `H` 也不用洗数据。

## 三档预设（数字固定，v1 不开放配置）

| 预设 | weight | H | 能否常驻 |
|---|---|---|---|
| 重要 core | 2048 | 73 天 | 是（146 天内 ≥512） |
| 长期 long | 256 | 73 天 | 否（<8 约 365 天） |
| 中期 mid | 128 | 14 天 | 否（<8 约 56 天） |

它们是**衰减算法的常数**，调坏的表现是「记忆一夜全没」，所以不进 `memory.toml`。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from loguru import logger

# ---------------------------------------------------------------- 常量（不开放配置）

# 关键阈值：w_eff ≥ 512 直接进上下文（「重要」常驻的分界）
KEY_THRESHOLD = 512
# 封顶：事件层「重要」预设即顶格
MAX_WEIGHT = 2048
# 消失阈值：w_eff < 8 = 想不起来了（不注入、不检索，数据保留）
VANISH_THRESHOLD = 8
# 用户可改权重的下界（上界即封顶）
MIN_WEIGHT = 1


class Preset(StrEnum):
    """三档半衰期预设（`memory_entries.preset` 的取值）。"""

    CORE = "core"  # 重要
    LONG = "long"  # 长期
    MID = "mid"  # 中期


@dataclass(frozen=True)
class PresetSpec:
    """一个预设的基准权重与半衰期。"""

    preset: Preset
    weight: int
    half_life_days: float

    @property
    def half_life_seconds(self) -> float:
        return self.half_life_days * 86400.0


# 数字全部固定（见模块 docstring）：它们不是「可调项」，是算法本身
PRESETS: dict[Preset, PresetSpec] = {
    Preset.CORE: PresetSpec(Preset.CORE, MAX_WEIGHT, 73.0),
    Preset.LONG: PresetSpec(Preset.LONG, 256, 73.0),
    Preset.MID: PresetSpec(Preset.MID, 128, 14.0),
}


def spec_of(preset: Preset | str) -> PresetSpec:
    """按预设名取规格；未知预设直接报错（不静默取默认）。"""
    try:
        key = Preset(preset)
    except ValueError as exc:
        raise ValueError(f"未知预设 {preset!r}（可选：core / long / mid）") from exc
    return PRESETS[key]


# ---------------------------------------------------------------- 衰减公式


def effective_weight(
    weight: int,
    half_life_days: float,
    *,
    now: datetime,
    last_reinforced_at: datetime,
) -> float:
    """`w_eff = weight × 0.5^(Δt / H)`——**连续曲线，没有台阶**。

    - Δt 为负（时钟回拨 / 未来时间）按 0 处理：不因时间异常给记忆「加分」。
    - 惰性计算、不落库：调用方每次现算，不存 score 列。
    """
    if weight <= 0:
        return 0.0
    if half_life_days <= 0:
        raise ValueError(f"半衰期必须为正，得到 {half_life_days}")
    elapsed = (now - last_reinforced_at).total_seconds()
    if elapsed <= 0:
        return float(weight)
    decay = math.pow(0.5, elapsed / (half_life_days * 86400.0))
    return float(weight) * decay


def effective_for_preset(
    preset: Preset | str,
    *,
    now: datetime,
    last_reinforced_at: datetime,
    weight: int | None = None,
) -> float:
    """按预设算 `w_eff`；`weight` 显式给出时用它（晋升后基准已变）。

    半衰期跟预设走，基准值跟行上的 `weight` 走——两者可以不同源。
    """
    spec = spec_of(preset)
    base = spec.weight if weight is None else weight
    return effective_weight(
        base, spec.half_life_days, now=now, last_reinforced_at=last_reinforced_at
    )


def threshold_age_days(weight: int, half_life_days: float, threshold: float) -> float:
    """从基准掉到 threshold 需要多少天（给文档 / 测试算「多久会忘」用）。

    解 threshold = weight × 0.5^(t/H) 得 t = H × log2(weight / threshold)。
    """
    if threshold <= 0 or weight <= threshold:
        return 0.0
    return half_life_days * math.log2(weight / threshold)


def entry_w_eff(entry: Any, now: datetime) -> float:
    """条目的有效权重(检索 / 注入 / 工具 / 随机回忆共用这一份)。

    未知预设(旧数据 / 手改库)按基准权重计并记 warning:一条坏数据不该拖垮整次调用。
    """
    last = getattr(entry, "last_reinforced_at", None) or entry.occurred_from
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC if now.tzinfo is not None else None)
    try:
        return effective_for_preset(
            entry.preset, now=now, last_reinforced_at=last, weight=entry.weight
        )
    except ValueError:
        logger.warning(
            f"条目 {getattr(entry, 'entry_id', '?')} 的 preset={entry.preset!r} 未知,"
            "w_eff 按 weight 计"
        )
        return float(entry.weight)


# ---------------------------------------------------------------- 状态判定


def is_key(w_eff: float) -> bool:
    """是否够「关键」：w_eff ≥ 512 直接进上下文。"""
    return w_eff >= KEY_THRESHOLD


def is_vanished(w_eff: float) -> bool:
    """是否已消失：w_eff < 8 不注入不检索（pin 除外，数据仍保留）。"""
    return w_eff < VANISH_THRESHOLD


def is_retrievable(w_eff: float) -> bool:
    """是否还能被检索到（消失阈值以上）。

    §6.1 的空窗回退用「仍可检索（w_eff ≥ 8）的事件」，就是这个判断。
    """
    return w_eff >= VANISH_THRESHOLD


# ---------------------------------------------------------------- 排序


@dataclass(frozen=True)
class DecayRow:
    """排序所需的最小字段集（后端各自投影成它）。"""

    entry_id: str
    w_eff: float
    last_reinforced_at: datetime
    occurred_from: datetime
    pinned_at: datetime | None = None


def sort_rows(rows: list[DecayRow]) -> list[DecayRow]:
    """按契约顺序排序：w_eff 降 → 最后强化降 → 发生时间降 → entry_id 降。

    浮点极少正好相等，但同一时刻写入的行仍要定死顺序——否则两次查询返回顺序不同，
    注入块内容会抖动，直接破坏 KV cache 前缀。

    实现说明：字符串没法取反，所以先按 entry_id 降序排一遍，再用**稳定排序**
    按其余数值键降序排——两次排序等价于「数值键优先、id 最后兜底」。
    """
    ordered = sorted(rows, key=lambda row: row.entry_id, reverse=True)
    return sorted(
        ordered,
        key=lambda row: (
            row.w_eff,
            row.last_reinforced_at.timestamp(),
            row.occurred_from.timestamp(),
        ),
        reverse=True,
    )


# ---------------------------------------------------------------- 晋升


@dataclass(frozen=True)
class PromotionDecision:
    """一次晋升判定的结果。"""

    promote: bool
    to_preset: Preset
    new_weight: int
    reason: str


def should_promote(
    *,
    preset: Preset | str,
    kind: str,
    distinct_hit_days: int,
    distinct_days_required: int = 5,
) -> PromotionDecision:
    """中期 → 长期判定（`MEMORY.md` §4.3）。

    规则：30 天滚动窗口内被**真实检索**覆盖 `promote_distinct_days` 个不同自然日
    → 中期升长期（weight 抬到 256、H 变 73）。

    三条硬边界：

    1. **只有 `kind=event` 参与晋升**——compact / 两周记被检索到也写命中记录，但不晋升；
    2. **止步于长期**——「重要」只能由模型标注或用户手动给，不能靠搜索刷上去；
    3. 已经是长期 / 重要的一律不晋升。

    自动随机回忆 / 兜底检索**不计入** `distinct_hit_days`——那是调用方的责任
    （那两条路径不写 `memory_hits`），本函数只看传进来的数。
    """
    if kind != "event":
        return PromotionDecision(False, spec_of(preset).preset, 0, "只有事件参与晋升")
    current = spec_of(preset).preset
    if current is not Preset.MID:
        return PromotionDecision(False, current, 0, f"当前是 {current}，晋升止步于长期")
    if distinct_days_required < 1:
        raise ValueError(f"晋升天数门槛必须为正，得到 {distinct_days_required}")
    if distinct_hit_days < distinct_days_required:
        return PromotionDecision(
            False,
            current,
            0,
            f"命中覆盖 {distinct_hit_days} 天，未达 {distinct_days_required} 天",
        )
    spec = PRESETS[Preset.LONG]
    return PromotionDecision(
        True, Preset.LONG, spec.weight, f"命中覆盖 {distinct_hit_days} 天，中期晋升长期"
    )


# ---------------------------------------------------------------- 事实层


@dataclass(frozen=True)
class FactDecaySpec:
    """事实层的衰减数字（§5.2：公式相同、数字不同）。"""

    weight: int
    half_life_days: float


# 事实不该三个月就忘：stated 一年、inferred 三个月
FACT_DECAY: dict[str, FactDecaySpec] = {
    "stated": FactDecaySpec(1024, 365.0),
    "inferred": FactDecaySpec(256, 90.0),
    "assumed": FactDecaySpec(256, 90.0),
}


def fact_effective_weight(
    source_kind: str,
    *,
    now: datetime,
    last_reinforced_at: datetime,
    weight: int | None = None,
) -> float:
    """事实层的 w_eff：复用同一公式，数字按 source_kind 取。"""
    spec = FACT_DECAY.get(source_kind)
    if spec is None:
        raise ValueError(f"未知 source_kind {source_kind!r}（可选：{sorted(FACT_DECAY)}）")
    base = spec.weight if weight is None else weight
    return effective_weight(
        base, spec.half_life_days, now=now, last_reinforced_at=last_reinforced_at
    )


# ---------------------------------------------------------------- 相似度地板


# 契约里的占位阈值（§5.3）：0.85 是**绝对值占位，不是校准值**
DEFAULT_SIMILARITY_THRESHOLD = 0.85
# 地板之上取多少偏移（相对口径的默认值）
DEFAULT_FLOOR_OFFSET = 0.12


def relative_threshold(
    *,
    similarity_floor: float = 0.0,
    threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    offset: float = DEFAULT_FLOOR_OFFSET,
) -> float:
    """把绝对阈值折成「地板 + 偏移」的相对阈值（§5.3）。

    **为什么不能直接用 0.85**：embedding 空间各向异性极强，语义无关的文本余弦也远大于 0
    （本机实测 Granite 97M：无关语句中位 **0.684**、95 分位 **0.731**，同义 0.91~0.94）。
    换模型之后绝对阈值立刻失效，只有「地板之上多少」才跨模型可比。

    口径：

    - 没有地板声明（0）→ 原样返回绝对阈值（没信息时不自作主张）；
    - 有地板 → min(绝对阈值, 地板 + 偏移)，但**不低于地板**（否则一切都被判相关）；
    - 绝对阈值本身低于地板时以地板为准——那是配置错误的方向，取保守侧。
    """
    if similarity_floor <= 0:
        return threshold
    relative = similarity_floor + max(0.0, offset)
    return max(similarity_floor, min(threshold, relative))


__all__ = [
    "DEFAULT_FLOOR_OFFSET",
    "DEFAULT_SIMILARITY_THRESHOLD",
    "FACT_DECAY",
    "KEY_THRESHOLD",
    "MAX_WEIGHT",
    "MIN_WEIGHT",
    "PRESETS",
    "VANISH_THRESHOLD",
    "DecayRow",
    "FactDecaySpec",
    "Preset",
    "PresetSpec",
    "PromotionDecision",
    "effective_for_preset",
    "effective_weight",
    "fact_effective_weight",
    "is_key",
    "is_retrievable",
    "is_vanished",
    "relative_threshold",
    "should_promote",
    "sort_rows",
    "spec_of",
    "threshold_age_days",
]
