"""时间归一:naive / aware 混用是记忆模块最容易出的静默错误。

一条规矩:**库里读出的时间一律按 aware 处理**;调用方给的 `now` 允许 naive
(chat 用 `datetime.now()`),naive 按**本地时区**解释;库里的 naive 值(旧数据)
按 **UTC** 解释(与 lite 方言的约定一致)。
"""

from __future__ import annotations

from datetime import UTC, datetime

from loguru import logger


def to_aware(moment: datetime, *, assume_utc: bool = False) -> datetime:
    """naive → aware;已有 tz 原样返回。"""
    if moment.tzinfo is not None:
        return moment
    if assume_utc:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone()


def parse_iso(value: object, fallback: datetime | None = None) -> datetime | None:
    """ISO8601(模型参数 / 库里的文本)→ aware datetime。

    空值返回 `fallback`;解析失败记 warning 并返回 `fallback`;naive 结果按
    `fallback` 的时区(没有就 UTC)补齐。
    """
    if value is None or value == "":
        return fallback
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            logger.warning(f"时间无法解析,按兜底值处理:{value!r}")
            return fallback
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=fallback.tzinfo if fallback else UTC)
    return moment


__all__ = ["parse_iso", "to_aware"]
