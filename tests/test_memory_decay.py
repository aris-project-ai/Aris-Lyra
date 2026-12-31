"""S10 T4：权重与衰减（纯函数，零 I/O）。

这个文件守的是**契约里的每个数字**：三档预设、两个阈值、半衰期精确减半、
「重要」在 146 天内常驻、中期 56 天消失、长期 365 天消失。

还有一条容易被做错的：**连续曲线不是台阶**——用逐日采样证明单调且无跳变。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aris.memory import decay
from aris.memory.decay import Preset

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def _at(days: float) -> datetime:
    """NOW 之前多少天。"""
    return NOW - timedelta(days=days)


# ---------------------------------------------------------------- 预设与常量


def test_preset_numbers_match_contract() -> None:
    """三档的基准权重与半衰期是契约数字，改了就红。"""
    assert decay.PRESETS[Preset.CORE].weight == 2048
    assert decay.PRESETS[Preset.CORE].half_life_days == 73.0
    assert decay.PRESETS[Preset.LONG].weight == 256
    assert decay.PRESETS[Preset.LONG].half_life_days == 73.0
    assert decay.PRESETS[Preset.MID].weight == 128
    assert decay.PRESETS[Preset.MID].half_life_days == 14.0


def test_thresholds_match_contract() -> None:
    assert decay.KEY_THRESHOLD == 512
    assert decay.MAX_WEIGHT == 2048
    assert decay.VANISH_THRESHOLD == 8


def test_unknown_preset_raises() -> None:
    """未知预设不静默取默认。"""
    with pytest.raises(ValueError, match="未知预设"):
        decay.spec_of("bogus")


def test_preset_accepts_string() -> None:
    """数据库里存的是字符串，要能直接传。"""
    assert decay.spec_of("mid").weight == 128


# ---------------------------------------------------------------- 公式


def test_at_zero_elapsed_equals_base_weight() -> None:
    for preset in (Preset.CORE, Preset.LONG, Preset.MID):
        w_eff = decay.effective_for_preset(preset, now=NOW, last_reinforced_at=NOW)
        assert w_eff == decay.PRESETS[preset].weight


@pytest.mark.parametrize(
    ("preset", "days"),
    [(Preset.CORE, 73), (Preset.LONG, 73), (Preset.MID, 14)],
)
def test_one_half_life_is_exactly_half(preset: Preset, days: float) -> None:
    """过恰好一个 H，权重正好减半（连续曲线的定义）。"""
    base = decay.PRESETS[preset].weight
    w_eff = decay.effective_for_preset(preset, now=NOW, last_reinforced_at=_at(days))
    assert w_eff == pytest.approx(base / 2, rel=1e-9)


def test_two_half_lives_is_quarter() -> None:
    w_eff = decay.effective_for_preset(Preset.MID, now=NOW, last_reinforced_at=_at(28))
    assert w_eff == pytest.approx(128 / 4, rel=1e-9)


def test_curve_is_continuous_no_steps() -> None:
    """**连续曲线，没有台阶**：逐小时采样必须严格单调递减，且相邻差很小。

    契约原文：「每过一个 H 正好减半，中间平滑下降；不是整数位移 >>」。
    如果实现用了位运算 / 整型台阶，这个测试会挂在「相邻差为 0」上。
    """
    values = [
        decay.effective_weight(128, 14.0, now=NOW, last_reinforced_at=NOW - timedelta(hours=h))
        for h in range(0, 24 * 15)
    ]
    # 严格单调递减（同一时刻不会出现相等）
    assert all(values[i] > values[i + 1] for i in range(len(values) - 1))
    # 没有台阶：相邻两小时的变化远小于 1（若按天取整会整段相等）
    diffs = [values[i] - values[i + 1] for i in range(len(values) - 1)]
    assert max(diffs) < 1.0
    assert min(diffs) > 0.0


def test_future_timestamp_does_not_gain_weight() -> None:
    """时钟回拨 / 未来时间不给记忆加分（Δt 负数按 0）。"""
    w_eff = decay.effective_for_preset(
        Preset.MID, now=NOW, last_reinforced_at=NOW + timedelta(days=5)
    )
    assert w_eff == 128


def test_zero_weight_returns_zero() -> None:
    assert decay.effective_weight(0, 14.0, now=NOW, last_reinforced_at=_at(3)) == 0.0


def test_zero_half_life_raises() -> None:
    with pytest.raises(ValueError, match="半衰期必须为正"):
        decay.effective_weight(128, 0, now=NOW, last_reinforced_at=NOW)


def test_explicit_weight_overrides_preset_base() -> None:
    """晋升 / 手动改基准后，半衰期跟预设走、基准跟 weight 走。"""
    default = decay.effective_for_preset(Preset.MID, now=NOW, last_reinforced_at=_at(14))
    doubled = decay.effective_for_preset(
        Preset.MID, now=NOW, last_reinforced_at=_at(14), weight=256
    )
    assert doubled == pytest.approx(default * 2, rel=1e-9)


# ---------------------------------------------------------------- 契约里的天数


def test_core_stays_key_for_146_days() -> None:
    """契约：重要记忆在 146 天内 w_eff ≥ 512（立刻常驻）。"""
    assert decay.threshold_age_days(2048, 73.0, 512) == pytest.approx(146.0)
    at_146 = decay.effective_for_preset(Preset.CORE, now=NOW, last_reinforced_at=_at(146))
    assert at_146 >= decay.KEY_THRESHOLD
    assert decay.is_key(at_146)


def test_mid_vanishes_around_56_days() -> None:
    """契约：中期 <8 约在 56 天。"""
    assert decay.threshold_age_days(128, 14.0, 8) == pytest.approx(56.0)
    just_before = decay.effective_for_preset(Preset.MID, now=NOW, last_reinforced_at=_at(55))
    after = decay.effective_for_preset(Preset.MID, now=NOW, last_reinforced_at=_at(57))
    assert decay.is_retrievable(just_before)
    assert decay.is_vanished(after)


def test_long_vanishes_around_365_days() -> None:
    assert decay.threshold_age_days(256, 73.0, 8) == pytest.approx(365.0)


# ---------------------------------------------------------------- 状态判定


def test_key_boundary_is_inclusive() -> None:
    assert decay.is_key(512)
    assert not decay.is_key(511.999)


def test_vanish_boundary_is_exclusive() -> None:
    """<8 才算消失：正好 8 仍可检索。"""
    assert not decay.is_vanished(8)
    assert decay.is_vanished(7.999)
    assert decay.is_retrievable(8)
    assert not decay.is_retrievable(7.999)


def test_key_entries_are_also_retrievable() -> None:
    assert decay.is_retrievable(512)
    assert decay.is_retrievable(2048)


# ---------------------------------------------------------------- 排序


def _row(entry_id: str, w_eff: float, reinforced: float, occurred: float) -> decay.DecayRow:
    return decay.DecayRow(
        entry_id=entry_id,
        w_eff=w_eff,
        last_reinforced_at=NOW - timedelta(days=reinforced),
        occurred_from=NOW - timedelta(days=occurred),
    )


def test_sort_by_effective_weight_desc() -> None:
    rows = [_row("a", 10.0, 0, 0), _row("b", 900.0, 0, 0), _row("c", 100.0, 0, 0)]
    assert [r.entry_id for r in decay.sort_rows(rows)] == ["b", "c", "a"]


def test_sort_breaks_tie_by_reinforced_then_occurred() -> None:
    """w_eff 相同时按最后强化降序，再按发生时间降序。"""
    rows = [
        _row("old", 100.0, 10, 10),
        _row("new", 100.0, 1, 20),
        _row("mid", 100.0, 5, 5),
    ]
    assert [r.entry_id for r in decay.sort_rows(rows)] == ["new", "mid", "old"]


def test_sort_is_stable_and_deterministic() -> None:
    """完全相同的行也必须定死顺序（否则注入块内容抖动，破坏 KV cache）。"""
    rows = [_row("a", 100.0, 1, 1), _row("b", 100.0, 1, 1), _row("c", 100.0, 1, 1)]
    first = [r.entry_id for r in decay.sort_rows(rows)]
    second = [r.entry_id for r in decay.sort_rows(list(reversed(rows)))]
    assert first == second == ["c", "b", "a"]


# ---------------------------------------------------------------- 晋升


def test_promote_mid_after_enough_distinct_days() -> None:
    decision = decay.should_promote(preset="mid", kind="event", distinct_hit_days=5)
    assert decision.promote
    assert decision.to_preset is Preset.LONG
    assert decision.new_weight == 256


def test_no_promote_below_threshold() -> None:
    decision = decay.should_promote(preset="mid", kind="event", distinct_hit_days=4)
    assert not decision.promote


def test_promotion_stops_at_long() -> None:
    """晋升止步于长期：长期再被搜也不会变成「重要」。"""
    decision = decay.should_promote(preset="long", kind="event", distinct_hit_days=99)
    assert not decision.promote
    assert decision.to_preset is Preset.LONG


def test_core_never_demotes_or_promotes() -> None:
    decision = decay.should_promote(preset="core", kind="event", distinct_hit_days=99)
    assert not decision.promote
    assert decision.to_preset is Preset.CORE


@pytest.mark.parametrize("kind", ["compact", "digest", "fortnightly_journal"])
def test_only_events_can_be_promoted(kind: str) -> None:
    """只有 kind=event 参与晋升（compact / 两周记被搜到也不晋升）。"""
    decision = decay.should_promote(preset="mid", kind=kind, distinct_hit_days=99)
    assert not decision.promote


def test_promotion_requires_positive_requirement() -> None:
    with pytest.raises(ValueError, match="晋升天数门槛必须为正"):
        decay.should_promote(
            preset="mid", kind="event", distinct_hit_days=5, distinct_days_required=0
        )


def test_configurable_requirement_is_honored() -> None:
    """promote_distinct_days 可配 5~7，这里验证 7 也生效。"""
    assert not decay.should_promote(
        preset="mid", kind="event", distinct_hit_days=6, distinct_days_required=7
    ).promote
    assert decay.should_promote(
        preset="mid", kind="event", distinct_hit_days=7, distinct_days_required=7
    ).promote


# ---------------------------------------------------------------- 事实层


def test_fact_decay_numbers_match_contract() -> None:
    """stated 一年、inferred 三个月（事实不该三个月就忘）。"""
    assert decay.FACT_DECAY["stated"].weight == 1024
    assert decay.FACT_DECAY["stated"].half_life_days == 365.0
    assert decay.FACT_DECAY["inferred"].weight == 256
    assert decay.FACT_DECAY["inferred"].half_life_days == 90.0


def test_fact_decay_uses_same_formula() -> None:
    a = decay.fact_effective_weight("stated", now=NOW, last_reinforced_at=_at(365))
    assert a == pytest.approx(512, rel=1e-9)


def test_unknown_source_kind_raises() -> None:
    with pytest.raises(ValueError, match="未知 source_kind"):
        decay.fact_effective_weight("bogus", now=NOW, last_reinforced_at=NOW)


# ---------------------------------------------------------------- 相似度地板


def test_no_floor_falls_back_to_absolute_threshold() -> None:
    """没有地板声明就原样返回 0.85（没信息时不自作主张）。"""
    assert decay.relative_threshold(similarity_floor=0.0) == 0.85


def test_floor_shifts_threshold_relative() -> None:
    """有地板时按「地板 + 偏移」算，而不是拿 0.85 硬套。

    本机实测 Granite 97M 地板 0.73：无关文本中位 0.684、95 分位 0.731。
    用绝对 0.85 会把「相关性一般」的也判成不相关，用 0.73+0.12=0.85 恰好在 95 分位之上。
    """
    assert decay.relative_threshold(similarity_floor=0.73) == pytest.approx(0.85)


def test_floor_never_drops_below_itself() -> None:
    """地板很高时不能把阈值压到地板以下，否则一切都被判相关。"""
    assert decay.relative_threshold(similarity_floor=0.9, offset=0.01) >= 0.9


def test_floor_with_low_absolute_threshold_takes_floor() -> None:
    """绝对阈值本身低于地板 = 配置错误方向，取保守侧（地板）。"""
    value = decay.relative_threshold(similarity_floor=0.8, threshold=0.5, offset=0.1)
    assert value >= 0.8


def test_relative_threshold_is_cross_model_comparable() -> None:
    """不同地板的模型各自算出的「相关」判定边界语义一致。"""
    weak_model = decay.relative_threshold(similarity_floor=0.4, offset=0.3)
    strong_model = decay.relative_threshold(similarity_floor=0.73, offset=0.12)
    assert weak_model == pytest.approx(0.7)
    assert strong_model == pytest.approx(0.85)
