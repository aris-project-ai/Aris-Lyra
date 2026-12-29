"""契约共享类型别名。

动态 JSON 边界先归一到别名再进入契约；业务类型只允许在 TYPE_CHECKING 下引用。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

# 动态 JSON：契约里统一用别名，不直接写裸 Any
type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]
type JsonObject = dict[str, JsonValue]

if TYPE_CHECKING:
    from psycopg import Connection

    type DbConnection = Connection[Any]

__all__ = ["JsonObject", "JsonValue"]
