"""autorun 触发表达式解析与漏跑判定（§4.11）。

trigger_type 三种：once / interval / cron。
cron 星期对外按标准 crontab（0/7 = 周日）或英文缩写名（MON/TUE/…）表达；
APScheduler 3.x 的 0 = 周一且拒绝 7，所以统一归一成英文缩写名再交给它。
"""

from __future__ import annotations

import datetime
from datetime import UTC
from zoneinfo import ZoneInfo

from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from .conf import utc_now

_DOW: dict[int, str] = {
    0: "SUN",
    1: "MON",
    2: "TUE",
    3: "WED",
    4: "THU",
    5: "FRI",
    6: "SAT",
    7: "SUN",
}
_NAMES = set(_DOW.values())


class TriggerError(ValueError):
    """触发表达式非法（可展示给用户）。"""


def normalize_cron(expr: str) -> str:
    """把标准 crontab 五段式的星期字段归一为英文缩写名。"""
    parts = expr.strip().split()
    if len(parts) != 5:
        raise TriggerError(f"cron 需要五段「分 时 日 月 周」，得到：{expr!r}")
    dow = parts[4].upper()
    tokens: list[str] = []
    for token in dow.split(","):
        base, slash, step = token.partition("/")
        if "-" in base:
            lo, hi = base.split("-", 1)
            a = _dow_token(lo)
            b = _dow_token(hi)
            tokens.append(f"{a}-{b}" + (f"/{step}" if slash else ""))
        elif base == "*":
            tokens.append("*" + (f"/{step}" if slash else ""))
        else:
            tokens.append(_dow_token(base) + (f"/{step}" if slash else ""))
    return " ".join([*parts[:4], ",".join(tokens)])


def _dow_token(token: str) -> str:
    up = token.strip().upper()
    if up in _NAMES:
        return up
    if up.isdigit():
        num = int(up)
        if 0 <= num <= 7:
            return _DOW[num]
    raise TriggerError(f"cron 星期字段非法：{token!r}（用 MON/TUE/… 或 0-7，0/7 = 周日）")


def build_trigger(
    trigger_type: str,
    trigger_expr: str,
    *,
    timezone: ZoneInfo,
    last_run_at: datetime.datetime | None = None,
    now: datetime.datetime | None = None,
) -> BaseTrigger:
    """构造 APScheduler 触发器（仅作计时器；不持有任务状态）。"""
    if trigger_type == "once":
        try:
            run_at = datetime.datetime.fromisoformat(trigger_expr.strip())
        except ValueError as exc:
            raise TriggerError(f"once 需要 ISO8601 时间点：{exc}") from exc
        if run_at.tzinfo is None:
            run_at = run_at.replace(tzinfo=timezone)
        return DateTrigger(run_date=run_at.astimezone(UTC), timezone=UTC)
    if trigger_type == "interval":
        try:
            seconds = float(trigger_expr.strip())
        except ValueError as exc:
            raise TriggerError(f"interval 需要秒数：{exc}") from exc
        if seconds <= 0:
            raise TriggerError("interval 秒数必须 > 0")
        return IntervalTrigger(
            seconds=seconds,
            start_date=(last_run_at or now or utc_now()),
            timezone=UTC,
        )
    if trigger_type == "cron":
        try:
            return CronTrigger.from_crontab(normalize_cron(trigger_expr), timezone=timezone)
        except ValueError as exc:
            raise TriggerError(f"cron 表达式非法：{exc}") from exc
    raise TriggerError(f"未知触发类型：{trigger_type!r}")


def next_fire_time(
    trigger: BaseTrigger, *, now: datetime.datetime | None = None
) -> datetime.datetime:
    """算 now 之后的下一次触发（UTC aware）。"""
    at = (now or utc_now()).astimezone(UTC)
    nxt = trigger.get_next_fire_time(None, at)
    if nxt is None:
        raise TriggerError("该触发表达式没有future触发时间")
    return nxt.astimezone(UTC)


def missed_run(
    scheduled_at: datetime.datetime | None,
    *,
    now: datetime.datetime | None = None,
    catch_up_window: int,
) -> tuple[bool, int]:
    """漏跑判定：返回 (是否应补跑, 丢弃条数)。

    超出 catch_up_window 不补跑；窗口内只补最近一次（更早的算丢弃）。
    """
    if scheduled_at is None:
        return False, 0
    at = now or utc_now()
    scheduled = (
        scheduled_at.astimezone(UTC) if scheduled_at.tzinfo else scheduled_at.replace(tzinfo=UTC)
    )
    lag = (at - scheduled).total_seconds()
    if lag <= 0:
        return False, 0
    if lag > catch_up_window:
        return False, 1
    return True, 0
