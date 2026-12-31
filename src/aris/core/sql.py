"""SQL 标识符的安全拼接（跨模块共用）。

## 为什么在 `core` 而不是 `store`

这是**纯字符串工具**：校验标识符合法性、拼出可安全插值进 SQL 的引用。
它不需要连接、不需要数据库、不认业务语义——放 `store` 会让业务模块为了拼一个表名
而跨模块 import（`test_import_boundaries.py` 会挡）。

## 唯一的规矩

**任何进 SQL 的标识符都必须过这里**。表名与 schema 名分别校验，
拼接时不接受未校验的字符串——这是防注入的唯一入口。
"""

from __future__ import annotations

import re

# 合法标识符：字母或下划线开头，其后字母 / 数字 / 下划线
# （不用 `quote_ident` 的转义兜底：非法名直接报错，避免掩盖拼错）
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class IdentifierError(ValueError):
    """非法 SQL 标识符（表名 / 列名 / schema 名）。"""


def quote_ident(name: str) -> str:
    """校验并引用标识符；非法名直接报错（不静默转义）。"""
    if not isinstance(name, str) or not _IDENTIFIER.match(name):
        raise IdentifierError(f"非法标识符: {name!r}（只允许字母/数字/下划线，且不以数字开头）")
    return f'"{name}"'


def qualified(table: str, schema: str | None = None) -> str:
    """把「表名 + 可选 schema」拼成合法的表引用（**两者各自校验**）。

    为什么要显式拼 schema 而不是 `SET search_path`（实测过，见
    `docs/process/v1/S10-memory-character.md` §7.1）：**连接池不重置 `search_path`**
    （`psycopg_pool` 的 `_reset` 是可选回调，我们建池时没传），`SET` 完会留在连接上
    被下一个人继承——A 角色的查询能读到 B 角色的数据。PostgreSQL 官方文档也把
    「把 schema 加进 search_path」列为信任边界问题。

    代价实测 99.6 µs/次（约 7%），远小于一次对话的耗时。
    """
    if schema is None:
        return quote_ident(table)
    return f"{quote_ident(schema)}.{quote_ident(table)}"


__all__ = ["IdentifierError", "qualified", "quote_ident"]
