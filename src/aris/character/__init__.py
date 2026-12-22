"""character 模块 —— 角色系统(S10 T16)。

一个角色 = `<data>/characters/<cid>/`,只有 `prompt.md`(人设正文)与
`character.toml`(配置)。本模块是「加载器 + 注册表」,经跨模块通讯总线(CMCB)
对外提供服务:

- 读:`character.system_prompt(cid)` / `list` / `resolve` / `thinking` / `error_text` /
  `model` / `fortnightly_model` / `platform_ids`;
- 写:`create` / `rename` / `set_prompt` / `set_model` / `set_library` /
  `set_fortnightly_model` / `delete` / `restore` / `purge`;
- 回收站:`trash`。

`cid` 必填处一律显式传(防静默串号);平台绑定以 `platforms.toml` 为准,角色侧现算。
"""

from __future__ import annotations

from typing import Any

from ..core import provide
from .bindings import platform_ids_for
from .carrier import (
    CHARACTER_FILE,
    CHARACTERS_DIR,
    PROMPT_FILE,
    CharacterInfo,
    CharacterProfile,
    CharacterStore,
    characters_root,
    get_store,
    reset_store,
    validate_cid,
)
from .prompt import DEFAULT_NAME

# ---------------------------------------------------------------- 读


def _system_prompt(cid: str) -> str:
    """返回指定角色的系统提示词（cid 必填：防静默串号）。"""
    return get_store().system_prompt(cid)


def _list() -> list[dict[str, Any]]:
    """角色列表(cid / 可读名 / 目录 / 记忆库 / 模型)。"""
    return [
        {
            "cid": info.cid,
            "name": info.name,
            "path": str(info.path),
            "library_id": info.library_id,
            "model": info.model,
        }
        for info in get_store().list()
    ]


def _resolve(cid: str | None = None) -> str:
    """选定角色 cid（显式给的校验存在；否则取默认 / 首次播种）。"""
    return get_store().resolve(cid)


def _thinking(cid: str) -> str | None:
    """该角色的思考档位（None = 不覆盖模型级；§4.3.1）。"""
    return get_store().load(cid).thinking


def _error_text(cid: str) -> str | None:
    """该角色的报错文案（None = 回落全局；§4.27⑬）。"""
    return get_store().load(cid).error_text


def _model(cid: str) -> str | None:
    """该角色绑定的模型（None = 用全局默认）。"""
    return get_store().load(cid).model


def _fortnightly_model(cid: str) -> str | None:
    """该角色的两周记专用模型（None = 沿解析链往下）。"""
    return get_store().load(cid).fortnightly_model


def _platform_ids(cid: str) -> list[str]:
    """平台账号 id(由 platforms 配置现算,不存镜像)。"""
    return platform_ids_for(cid)


# ---------------------------------------------------------------- 写


def _profile_dict(profile: CharacterProfile) -> dict[str, Any]:
    return {
        "cid": profile.cid,
        "name": profile.name,
        "library_id": profile.library_id,
        "model": profile.model,
        "fortnightly_model": profile.fortnightly_model,
    }


def _create(
    name: str | None = None,
    cid: str | None = None,
    prompt: str | None = None,
    library_id: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """新建角色(cid 可手填,留空自动生成 12 位十六进制)。"""
    profile = get_store().create(
        name=name or DEFAULT_NAME,
        cid=cid,
        prompt_text=prompt,
        library_id=library_id,
        model=model,
    )
    return _profile_dict(profile)


def _rename(cid: str, name: str) -> dict[str, Any]:
    return _profile_dict(get_store().rename(cid, name))


def _set_prompt(cid: str, text: str) -> dict[str, Any]:
    return _profile_dict(get_store().set_prompt(cid, text))


def _set_model(cid: str, model: str | None) -> dict[str, Any]:
    return _profile_dict(get_store().set_model(cid, model))


def _set_fortnightly_model(cid: str, model: str | None) -> dict[str, Any]:
    return _profile_dict(get_store().set_fortnightly_model(cid, model))


def _set_library(cid: str, library_id: str | None) -> dict[str, Any]:
    return _profile_dict(get_store().set_library(cid, library_id))


def _delete(cid: str) -> dict[str, Any]:
    """软删除(进回收站;记忆库保留)。"""
    target = get_store().soft_delete(cid)
    return {"ok": True, "cid": cid, "trash": target.name}


def _trash() -> list[dict[str, Any]]:
    return get_store().trash()


def _restore(trash_name: str) -> dict[str, Any]:
    cid = get_store().restore(trash_name)
    return {"ok": True, "cid": cid}


def _purge(trash_name: str) -> dict[str, Any]:
    get_store().purge(trash_name)
    return {"ok": True, "trash": trash_name}


def register() -> None:
    """注册 character 的总线服务（由组装根按模块开关显式调用）。"""
    provide("character.system_prompt", _system_prompt)
    provide("character.list", _list)
    provide("character.resolve", _resolve)
    provide("character.thinking", _thinking)
    provide("character.error_text", _error_text)
    provide("character.model", _model)
    provide("character.fortnightly_model", _fortnightly_model)
    provide("character.platform_ids", _platform_ids)
    provide("character.create", _create)
    provide("character.rename", _rename)
    provide("character.set_prompt", _set_prompt)
    provide("character.set_model", _set_model)
    provide("character.set_fortnightly_model", _set_fortnightly_model)
    provide("character.set_library", _set_library)
    provide("character.delete", _delete)
    provide("character.trash", _trash)
    provide("character.restore", _restore)
    provide("character.purge", _purge)


__all__ = [
    "CHARACTERS_DIR",
    "CHARACTER_FILE",
    "DEFAULT_NAME",
    "PROMPT_FILE",
    "CharacterInfo",
    "CharacterProfile",
    "CharacterStore",
    "characters_root",
    "get_store",
    "reset_store",
    "validate_cid",
]
