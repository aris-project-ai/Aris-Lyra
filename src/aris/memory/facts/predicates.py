"""谓词表:代码内常量,带基数(`MEMORY.md` §5.2)。

- **单值**谓词来了新值 → 旧的 `status=superseded`、`superseded_at=now()`,
  `valid_to` 只在知道现实失效时间时才填(绝不用系统时间冒充世界时间);
- **多值**谓词并存,不做覆盖。

谓词是枚举,不是自由文本:模型返回未定义谓词时**丢弃该条事实 + 记 warning**,
不整轮失败(宽容降级,但不静默)。
"""

from __future__ import annotations

from enum import StrEnum


class Predicate(StrEnum):
    """事实谓词(单值 5 个 + 多值 5 个)。"""

    # 单值:同主体同谓词只留一条 active
    NAME = "name"
    CALLED_AS = "called_as"
    BIRTHDAY = "birthday"
    LIVES_IN = "lives_in"
    WORKS_AT = "works_at"
    # 多值:并存
    LIKES = "likes"
    DISLIKES = "dislikes"
    KNOWS = "knows"
    PROMISED = "promised"
    FEELS_ABOUT = "feels_about"


SINGLE_VALUE: tuple[str, ...] = (
    Predicate.NAME,
    Predicate.CALLED_AS,
    Predicate.BIRTHDAY,
    Predicate.LIVES_IN,
    Predicate.WORKS_AT,
)
MULTI_VALUE: tuple[str, ...] = (
    Predicate.LIKES,
    Predicate.DISLIKES,
    Predicate.KNOWS,
    Predicate.PROMISED,
    Predicate.FEELS_ABOUT,
)
PREDICATES: tuple[str, ...] = SINGLE_VALUE + MULTI_VALUE


class UnknownPredicate(ValueError):
    """模型给了谓词表以外的谓词(该条事实丢弃)。"""


def validate(predicate: str) -> str:
    """校验并归一化谓词(去空白、小写);未知谓词抛 `UnknownPredicate`。"""
    clean = (predicate or "").strip().lower()
    if clean not in PREDICATES:
        raise UnknownPredicate(f"未知谓词 {predicate!r}(可用:{', '.join(PREDICATES)})")
    return clean


def is_single_value(predicate: str) -> bool:
    """是否单值谓词(新值覆盖旧值)。"""
    return predicate in SINGLE_VALUE


__all__ = [
    "MULTI_VALUE",
    "PREDICATES",
    "SINGLE_VALUE",
    "Predicate",
    "UnknownPredicate",
    "is_single_value",
    "validate",
]
