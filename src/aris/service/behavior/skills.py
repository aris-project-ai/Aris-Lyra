"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.service.types import JsonObject

from aris.core.bus import service


@service
def create(name: str, description: str) -> tuple[bool, str]:
    """创建技能目录 + 初始化 SKILL.md。成功返回 (True, "")，失败给出原因。"""
    raise NotImplementedError


@service
def delete(name: str) -> bool:
    """删除技能目录（防御：拒绝删除 skills 根目录自身）。"""
    raise NotImplementedError


@service
def detail(name: str) -> JsonObject | None:
    """读取单个技能详情（SKILL.md 全文 + 是否有 tools.py）。"""
    raise NotImplementedError


@service
def list() -> builtins.list[JsonObject]:
    """扫描技能目录，返回 name + description（frontmatter 解析）。"""
    raise NotImplementedError


@service
def import_zip(path: str) -> str:
    """从 zip 导入一个用户技能，返回技能名；同名冲突或校验失败抛 SkillImportError。"""
    raise NotImplementedError


@service
def menu() -> str:
    raise NotImplementedError


@service
def save(name: str, content: str) -> bool:
    """保存技能编辑（覆盖 SKILL.md 全文）。"""
    raise NotImplementedError


__all__ = [
    "create",
    "delete",
    "detail",
    "import_zip",
    "list",
    "menu",
    "save",
]
