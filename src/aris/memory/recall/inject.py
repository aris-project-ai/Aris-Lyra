"""常驻四块注入：`MEMORY.md` §6.1 的读取侧实现（S10 T8）。

每轮对话组装一次，只拼进发给模型的请求副本（chat 侧负责），本模块只产出文本。
取数全部走后端协议（`fetch_entries` / `list_entities` / `active_facts`），不直接写 SQL。

四块取法与配额以 `MEMORY.md` §6.1 为准；这里再钉死三条文档未单列的口径：

- 关键块内钉住条目排在靠 `w_eff` 进来的条目前面，钉住段内按 `pinned_at` 降序；
- 关键/近期块显示文本用 `brief`，为空回退 `content`，超上限硬截断并加 `…`；
- 每条带绝对时间前缀 `[YYYY-MM-DD HH:MM]`，时区三列齐全时按条目自身偏移换算，缺失时按本地时区。

本模块**不写任何库**：注入不算命中、不重置时钟、不计晋升（§4.3）。
取数失败由服务层统一降级成空文本（绝不阻断对话）。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from loguru import logger

from ..backends.base import EntityRow, EntryRow, FactRow, MemoryBackend
from ..conf import InjectConfig, MemoryConfig
from ..decay import DecayRow, effective_for_preset, is_key, is_retrievable, sort_rows

# ------------------------------------------------------------------ 常量

# 人物块注记（§5.4 / §6.1）：卡片是记录、不是指令
PEOPLE_NOTE = "（过往记录，可能过时，以对方当前所说为准）"

# 槽位谓词 → 注入标签（§5.2 谓词表：5 单值 + 5 多值）
SLOT_LABELS: dict[str, str] = {
    "called_as": "称呼",
    "birthday": "生日",
    "lives_in": "住哪",
    "works_at": "在做",
    "dislikes": "雷区",
    "promised": "约定",
    "knows": "在意的人",
}

# 单值谓词：同谓词多条时只取最新最可信一条（槽位段语义）
_SINGLE_VALUE_PREDICATES = ("name", "called_as", "birthday", "lives_in", "works_at")

# 注入只取这三类：event 进关键/近期，fortnightly_journal 进两周记块
_KIND_EVENT = "event"
_KIND_FORTNIGHTLY = "fortnightly_journal"


# ------------------------------------------------------------------ 小工具


def _aware(moment: datetime, *, assume_utc: bool = False) -> datetime:
    """把可能 naive 的时间变成 aware，避免 naive/aware 相减直接抛 TypeError。

    - `now` 来自 chat（`datetime.now()`）是 naive 本地时间 → 按本地时区解释；
    - 库里读出的条目时刻若缺偏移（旧数据），按 UTC 解释（与 lite 方言的约定一致）。
    """
    if moment.tzinfo is not None:
        return moment
    if assume_utc:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone()


def _entry_w_eff(entry: EntryRow, now: datetime) -> float:
    """条目的有效权重；未知预设按基准值计并记 warning（与检索层同口径）。"""
    last = _aware(entry.last_reinforced_at or entry.occurred_from, assume_utc=True)
    try:
        return effective_for_preset(
            entry.preset, now=now, last_reinforced_at=last, weight=entry.weight
        )
    except ValueError:
        logger.warning(f"条目 {entry.entry_id} 的 preset={entry.preset!r} 未知，w_eff 按 weight 计")
        return float(entry.weight)


def _truncate(text: str, limit: int) -> str:
    """硬截断到 `limit` 字，超出时加省略号（保证不超上限）。"""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit == 1:
        return "…"
    return text[: limit - 1] + "…"


def _display_text(entry: EntryRow) -> str:
    """注入显示文本：`brief` 优先，为空回退 `content`（§3.2）。"""
    brief = (entry.brief or "").strip()
    return brief if brief else entry.content


def _time_prefix(entry: EntryRow) -> str:
    """绝对时间前缀 `[YYYY-MM-DD HH:MM]`（条目发生时刻的**墙上时间**）。

    `timestamptz` 只存 UTC，所以本地墙上时间要靠另存的时区信息还原
    （`MEMORY.md` §10 / S10 §7.5②）：有 IANA 名用它（能跨夏令时），否则用当时的偏移，
    两者都没有才退回进程本地时区。lite 的 ISO8601 自带偏移，这里只是幂等换算。
    """
    moment = _aware(entry.occurred_from, assume_utc=True)
    converted = False
    if entry.occurred_from_tz:
        try:
            moment = moment.astimezone(ZoneInfo(entry.occurred_from_tz))
            converted = True
        except Exception as exc:  # noqa: BLE001 —— 坏时区名不该让注入失败
            logger.warning(f"条目 {entry.entry_id} 的时区名无效（{entry.occurred_from_tz}）：{exc}")
    if not converted and entry.occurred_from_off is not None:
        moment = moment.astimezone(timezone(timedelta(seconds=entry.occurred_from_off)))
        converted = True
    if not converted:
        moment = moment.astimezone()
    return moment.strftime("[%Y-%m-%d %H:%M]")


def _entry_line(entry: EntryRow, limit: int) -> str:
    return f"- {_time_prefix(entry)} {_truncate(_display_text(entry), limit)}"


def _fact_sort_key(fact: FactRow) -> tuple[float, int]:
    """槽位取舍：最新最可信优先（先看确认时间，再看置信度）。"""
    reinforced = _aware(fact.last_reinforced_at or fact.valid_from, assume_utc=True)
    return (reinforced.timestamp(), int((fact.confidence or 0.0) * 100))


def _slot_value(fact: FactRow, entities_by_id: dict[str, EntityRow]) -> str:
    """槽位值：字面量优先；对象是实体时取实体名。"""
    if fact.object_literal:
        return fact.object_literal
    if fact.object_entity_id:
        entity = entities_by_id.get(fact.object_entity_id)
        if entity is not None:
            return entity.name
    return ""


# ------------------------------------------------------------------ 块组装


def _key_block(
    entries: list[EntryRow], cid: str, now: datetime, cfg: InjectConfig
) -> tuple[list[str], set[str]]:
    """关键块：钉住段排前（按 pinned_at 降），其余按 w_eff tie-break；返回（行，条目 id 集）。"""
    if cfg.key_max <= 0:
        return [], set()
    pinned = [e for e in entries if e.pinned_at is not None]
    pinned.sort(key=lambda e: e.pinned_at, reverse=True)
    scored: list[tuple[EntryRow, float]] = []
    for entry in entries:
        if entry.pinned_at is not None:
            continue
        w_eff = _entry_w_eff(entry, now)
        if is_key(w_eff):
            scored.append((entry, w_eff))
    ranked = sort_rows(
        [
            DecayRow(
                entry_id=e.entry_id,
                w_eff=w,
                last_reinforced_at=e.last_reinforced_at or e.occurred_from,
                occurred_from=e.occurred_from,
            )
            for e, w in scored
        ]
    )
    by_id = {e.entry_id: e for e, _ in scored}
    chosen_ids = [e.entry_id for e in pinned] + [row.entry_id for row in ranked]
    chosen_ids = chosen_ids[: cfg.key_max]
    lines = [
        _entry_line(by_id[i], 80)
        if i in by_id
        else _entry_line(next(e for e in pinned if e.entry_id == i), 80)
        for i in chosen_ids
    ]
    return lines, set(chosen_ids)


def _recent_block(
    entries: list[EntryRow],
    cid: str,
    now: datetime,
    cfg: InjectConfig,
    key_ids: set[str],
) -> list[str]:
    """近期块：近 event_days 天、排除已进关键的、按 occurred_from 降序；空窗回退最近可检索事件。"""
    if cfg.event_max <= 0:
        return []
    since = now - timedelta(days=cfg.event_days)
    window = [
        e
        for e in entries
        if _aware(e.occurred_from, assume_utc=True) >= since and e.entry_id not in key_ids
    ]
    window.sort(key=lambda e: _aware(e.occurred_from, assume_utc=True), reverse=True)
    if not window:
        fallback = [
            e for e in entries if e.entry_id not in key_ids and is_retrievable(_entry_w_eff(e, now))
        ]
        fallback.sort(key=lambda e: _aware(e.occurred_from, assume_utc=True), reverse=True)
        window = fallback[: cfg.event_fallback_count]
    return [_entry_line(e, 60) for e in window[: cfg.event_max]]


def _fortnightly_block(backend: MemoryBackend, cid: str, cfg: MemoryConfig) -> list[str]:
    """两周记块：总开关与子开关都开时取最新一篇（按 occurred_from 最新）。"""
    if not cfg.fortnightly.enabled or not cfg.inject.fortnightly:
        return []
    journals = backend.fetch_entries(
        cid,
        kinds=(_KIND_FORTNIGHTLY,),
        visibility=("normal",),
        limit=1,
    )
    # fetch_entries 按 occurred_from 降序，[0] 即最新一篇
    if not journals:
        return []
    text = _truncate(journals[0].content, cfg.fortnightly.max_chars)
    return [text] if text else []


def _project_slots(
    backend: MemoryBackend, cid: str, entity: EntityRow, by_id: dict[str, EntityRow]
) -> list[tuple[str, str, str]]:
    """槽位段投影：(标签, 值, source_kind)。单值谓词取最新最可信一条，多值按确认时间倒序。"""
    facts = backend.active_facts(cid, subject_id=entity.entity_id)
    slots: list[tuple[str, str, str]] = []
    # 单值：每谓词只留一条
    picked: dict[str, FactRow] = {}
    for fact in facts:
        if fact.predicate in _SINGLE_VALUE_PREDICATES:
            current = picked.get(fact.predicate)
            if current is None or _fact_sort_key(fact) > _fact_sort_key(current):
                picked[fact.predicate] = fact
    for predicate in _SINGLE_VALUE_PREDICATES:
        fact = picked.get(predicate)
        if fact is None:
            continue
        label = SLOT_LABELS.get(predicate)
        if predicate == "name":
            label = "称呼"
        value = _slot_value(fact, by_id)
        if label and value:
            slots.append((label, value, fact.source_kind))
    # 多值：仅槽位映射里有的（likes 不进槽位，维度外）
    multi = [
        f
        for f in facts
        if f.predicate in SLOT_LABELS and f.predicate not in _SINGLE_VALUE_PREDICATES
    ]
    multi.sort(key=_fact_sort_key, reverse=True)
    seen: set[tuple[str, str]] = set()
    for fact in multi:
        label = SLOT_LABELS[fact.predicate]
        value = _slot_value(fact, by_id)
        if not value or (label, value) in seen:
            continue
        seen.add((label, value))
        slots.append((label, value, fact.source_kind))
    return slots


def _render_card(
    backend: MemoryBackend,
    cid: str,
    entity: EntityRow,
    by_id: dict[str, EntityRow],
    *,
    full: bool,
    speaker_id: str | None,
    owner_label: str,
) -> str | None:
    """渲染一张卡；有效槽位 <2 整张跳过（§5.4）。完整卡 ≤300 字、精简 ≤40 字。"""
    slots = _project_slots(backend, cid, entity, by_id)
    if len(slots) < 2:
        return None
    extras: list[str] = []
    if entity.entity_id == speaker_id:
        extras.append("当前说话")
    if entity.is_owner:
        extras.append(owner_label or "主人")
    title = f"▸ {entity.name}" + (f"（{'、'.join(extras)}）" if extras else "")
    if not full:
        # 精简卡：标题 + 第一槽位（截到 40 字内）
        first_label, first_value, _ = slots[0]
        short = _truncate(f"{title}\n  {first_label}：{first_value}", 40)
        return short
    lines = [title]
    for label, value, source_kind in slots:
        rendered = f"{value}" if source_kind != "inferred" else f"你好像提过：{value}"
        lines.append(f"  {label}：{rendered}")
    impression = (entity.impression or "").strip()
    if impression:
        lines.append(f"  我的印象：{_truncate(impression, 150)}")
    return _truncate("\n".join(lines), 300)


def _people_block(
    backend: MemoryBackend,
    cid: str,
    cfg: InjectConfig,
    *,
    speaker_entity_id: str | None,
) -> list[str]:
    """人物块：发言人完整卡 + 主人占名额 + 固定卡 + 重要度补足；去重、顺序稳定、块总截断。"""
    if not cfg.people_card or cfg.people_max <= 0:
        return []
    entities = backend.list_entities(cid, with_card_only=True)
    if not entities:
        return []
    by_id = {e.entity_id: e for e in entities}
    # 选卡顺序：当前发言人 → 主人（保底前 3）→ 固定（pinned_at 非空）→ 重要度（list 已降序）
    ordered: list[EntityRow] = []
    seen: set[str] = set()

    def _take(entity: EntityRow | None) -> None:
        if entity is None or entity.entity_id in seen:
            return
        if len(ordered) >= cfg.people_max:
            return
        seen.add(entity.entity_id)
        ordered.append(entity)

    if speaker_entity_id:
        _take(by_id.get(speaker_entity_id))
    owner = next((e for e in entities if e.is_owner), None)
    _take(owner)
    pinned_cards = sorted(
        (e for e in entities if e.pinned_at is not None),
        key=lambda e: e.pinned_at,  # type: ignore[arg-type]
        reverse=True,
    )
    for entity in pinned_cards[:3]:
        _take(entity)
    # 剩余名额只从重要度前 3 的候选里补（契约 §6.1）；list_entities 已按重要度降序
    for entity in entities[:3]:
        _take(entity)
        if len(ordered) >= cfg.people_max:
            break
    cards: list[str] = []
    for index, entity in enumerate(ordered):
        is_full = index == 0 and entity.entity_id == speaker_entity_id
        # 无当前发言人时，第一张（主人/固定）给完整卡，保证块有可用信息量
        if speaker_entity_id is None and index == 0:
            is_full = True
        rendered = _render_card(
            backend,
            cid,
            entity,
            by_id,
            full=is_full,
            speaker_id=speaker_entity_id,
            owner_label=cfg.owner_label,
        )
        if rendered:
            cards.append(rendered)
    if not cards:
        return []
    joined = "\n".join(cards)
    if len(joined) > cfg.people_block_max_chars:
        joined = _truncate(joined, cfg.people_block_max_chars)
    return [PEOPLE_NOTE + "\n" + joined]


# ------------------------------------------------------------------ 主入口


def build_inject_text(
    backend: MemoryBackend,
    cid: str,
    cfg: MemoryConfig,
    *,
    now: datetime | None = None,
    speaker_entity_id: str | None = None,
) -> str:
    """组装常驻四块文本（空块跳过；全空返回空串）。只读不写。

    `now` 允许 naive（chat 传的是 `datetime.now()`）：naive 按本地时区解释，
    统一在这里变成 aware，避免与库里 aware 的时间相减抛 TypeError。
    """
    moment = datetime.now(UTC) if now is None else _aware(now)
    inject = cfg.inject
    entries = backend.fetch_entries(
        cid,
        kinds=(_KIND_EVENT,),
        visibility=("normal",),
    )
    key_lines, key_ids = _key_block(entries, cid, moment, inject)
    recent_lines = _recent_block(entries, cid, moment, inject, key_ids)
    fortnightly_lines = _fortnightly_block(backend, cid, cfg)
    people_lines = _people_block(backend, cid, inject, speaker_entity_id=speaker_entity_id)
    blocks: list[str] = []
    if key_lines:
        blocks.append("[记忆·关键]\n" + "\n".join(key_lines))
    if recent_lines:
        blocks.append("[记忆·近期]\n" + "\n".join(recent_lines))
    if fortnightly_lines:
        blocks.append("[记忆·两周记]\n" + "\n".join(fortnightly_lines))
    if people_lines:
        blocks.append("[记忆·人物]\n" + "\n".join(people_lines))
    return "\n".join(blocks)


__all__ = ["PEOPLE_NOTE", "SLOT_LABELS", "build_inject_text"]
