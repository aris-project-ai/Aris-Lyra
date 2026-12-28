"""契约模块（路径自动派生）。"""

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject

from aris.core.bus import service


@service
def create(
    name: str | None = None,
    cid: str | None = None,
    prompt: str | None = None,
    library_id: str | None = None,
    model: str | None = None,
) -> JsonObject:
    """新建角色(cid 可手填,留空自动生成 12 位十六进制)。"""
    raise NotImplementedError


@service
def delete(cid: str) -> JsonObject:
    """软删除(进回收站;记忆库保留)。"""
    raise NotImplementedError


@service
def error_text(cid: str) -> str | None:
    """该角色的报错文案（None = 回落全局；§4.27⑬）。"""
    raise NotImplementedError


@service
def fortnightly_model(cid: str) -> str | None:
    """该角色的两周记专用模型（None = 沿解析链往下）。"""
    raise NotImplementedError


@service
def list() -> builtins.list[JsonObject]:
    """角色列表(cid / 可读名 / 目录 / 记忆库 / 模型)。"""
    raise NotImplementedError


@service
def model(cid: str) -> str | None:
    """该角色绑定的模型（None = 用全局默认）。"""
    raise NotImplementedError


@service
def platform_ids(cid: str) -> builtins.list[str]:
    """平台账号 id(由 platforms 配置现算,不存镜像)。"""
    raise NotImplementedError


@service
def purge(trash_name: str) -> JsonObject:
    raise NotImplementedError


@service
def rename(cid: str, name: str) -> JsonObject:
    raise NotImplementedError


@service
def resolve(cid: str | None = None) -> str:
    """选定角色 cid（显式给的校验存在；否则取默认 / 首次播种）。"""
    raise NotImplementedError


@service
def restore(trash_name: str) -> JsonObject:
    raise NotImplementedError


@service
def set_fortnightly_model(cid: str, model: str | None) -> JsonObject:
    raise NotImplementedError


@service
def set_library(cid: str, library_id: str | None) -> JsonObject:
    raise NotImplementedError


@service
def set_model(cid: str, model: str | None) -> JsonObject:
    raise NotImplementedError


@service
def set_prompt(cid: str, text: str) -> JsonObject:
    raise NotImplementedError


@service
def system_prompt(cid: str) -> str:
    """返回指定角色的系统提示词（cid 必填：防静默串号）。"""
    raise NotImplementedError


@service
def thinking(cid: str) -> str | None:
    """该角色的思考档位（None = 不覆盖模型级；§4.3.1）。"""
    raise NotImplementedError


@service
def trash() -> builtins.list[JsonObject]:
    raise NotImplementedError


__all__ = [
    "create",
    "delete",
    "error_text",
    "fortnightly_model",
    "list",
    "model",
    "platform_ids",
    "purge",
    "rename",
    "resolve",
    "restore",
    "set_fortnightly_model",
    "set_library",
    "set_model",
    "set_prompt",
    "system_prompt",
    "thinking",
    "trash",
]
