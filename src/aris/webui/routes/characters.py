"""角色管理页（S10 T18，§4.8）：单独一个界面，不与记忆页混。

- 列表 / 选定：`character.list`，详情含人设、记忆库、模型、平台绑定；
- 创建：支持手填或导入 `.md` / `.txt` 人设；
- 编辑：改名、改人设、模型、记忆库；
- 生命周期：软删除（回收站）、恢复、彻底删除（记忆库默认不动）。

路由只做表单转发，全部经总线 `character.*` 与 `memory.libraries`。
"""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from loguru import logger

from aris.service.character import create as bus_character_create
from aris.service.character import delete as bus_character_delete
from aris.service.character import list as bus_character_list
from aris.service.character import platform_ids as bus_character_platform_ids
from aris.service.character import purge as bus_character_purge
from aris.service.character import rename as bus_character_rename
from aris.service.character import restore as bus_character_restore
from aris.service.character import set_library as bus_character_set_library
from aris.service.character import set_model as bus_character_set_model
from aris.service.character import set_prompt as bus_character_set_prompt
from aris.service.character import system_prompt as bus_character_system_prompt
from aris.service.character import trash as bus_character_trash
from aris.service.memory.libraries import create as bus_memory_libraries_create
from aris.service.memory.libraries import list as bus_memory_libraries_list

from ..templates import render

router = APIRouter()


def _back(cid: str = "", *, notice: str = "", error: str = "") -> str:
    params: dict[str, str] = {}
    if cid:
        params["cid"] = cid
    if notice:
        params["notice"] = notice
    if error:
        params["error"] = error
    return "/characters" + (("?" + urlencode(params)) if params else "")


def _roles() -> list[dict]:
    if not bus_character_list.bound:
        return []
    try:
        return bus_character_list() or []
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"读取角色列表失败：{exc}")
        return []


@router.get("/characters", response_class=HTMLResponse)
def characters_page(
    request: Request, cid: str = "", notice: str = "", error: str = ""
) -> HTMLResponse:
    """角色列表 + 选中角色详情 + 回收站。"""
    roles = _roles()
    chosen = next((role for role in roles if role["cid"] == cid), roles[0] if roles else None)
    context: dict = {
        "roles": roles,
        "role": chosen,
        "notice": notice,
        "error": error,
        "enabled": bus_character_list.bound,
        "trash": [],
        "libraries": [],
        "platforms": [],
        "prompt": "",
    }
    if chosen is not None:
        context.update(
            {
                "platforms": bus_character_platform_ids(chosen["cid"]) or [],
                "prompt": bus_character_system_prompt(chosen["cid"]) or "",
            }
        )
    try:
        context["trash"] = bus_character_trash() or []
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"读取角色回收站失败：{exc}")
    if bus_memory_libraries_list.bound:
        try:
            context["libraries"] = bus_memory_libraries_list() or []
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"读取记忆库列表失败：{exc}")
    return render(request, "characters.html", context, active_page="characters")


@router.post("/characters/create")
async def characters_create(
    name: str = Form(""),
    cid: str = Form(""),
    persona_text: str = Form(""),
    library_id: str = Form(""),
    library_name: str = Form(""),
    library_backend: str = Form("memory-lite"),
    model: str = Form(""),
    persona_file: UploadFile | None = File(default=None),  # noqa: B008
) -> RedirectResponse:
    """新建角色；人设可以手填或上传，也可顺手新建一个记忆库。"""
    prompt = persona_text.strip()
    if persona_file is not None and persona_file.filename:
        data = await persona_file.read()
        prompt = data.decode("utf-8", "replace").strip()
    try:
        if library_name.strip():
            info = bus_memory_libraries_create(library_name.strip(), library_backend)
            library_id = str(info["library_id"])
        created = bus_character_create(
            name or None,
            cid or None,
            prompt or None,
            library_id or None,
            model or None,
        )
        return RedirectResponse(
            _back(str(created["cid"]), notice=f"已创建角色 {created['cid']}"), status_code=303
        )
    except Exception as exc:  # noqa: BLE001
        from ._pg_hint import friendly_pg_error

        return RedirectResponse(_back(error=friendly_pg_error(exc)), status_code=303)


@router.post("/characters/update")
def characters_update(
    cid: str = Form(...),
    action: str = Form(...),
    value: str = Form(""),
) -> RedirectResponse:
    """改名 / 改人设 / 改模型 / 改记忆库。"""
    try:
        if action == "rename":
            bus_character_rename(cid, value)
        elif action == "prompt":
            bus_character_set_prompt(cid, value)
        elif action == "model":
            bus_character_set_model(cid, value or None)
        elif action == "library":
            bus_character_set_library(cid, value or None)
        else:
            raise ValueError(f"未知操作：{action}")
        return RedirectResponse(_back(cid, notice="角色已更新"), status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(_back(cid, error=f"{type(exc).__name__}: {exc}"), status_code=303)


@router.post("/characters/delete")
def characters_delete(cid: str = Form(...), confirm: str = Form("")) -> RedirectResponse:
    """软删除（进回收站；记忆库保留）。"""
    if confirm != "yes":
        return RedirectResponse(_back(cid, error="删除需要确认"), status_code=303)
    try:
        result = bus_character_delete(cid)
        return RedirectResponse(
            _back(notice=f"已移入回收站：{result.get('trash', cid)}"), status_code=303
        )
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(_back(cid, error=f"{type(exc).__name__}: {exc}"), status_code=303)


@router.post("/characters/restore")
def characters_restore(trash_name: str = Form(...)) -> RedirectResponse:
    """从回收站恢复。"""
    try:
        result = bus_character_restore(trash_name)
        return RedirectResponse(
            _back(str(result.get("cid", "")), notice="角色已恢复"), status_code=303
        )
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(_back(error=f"{type(exc).__name__}: {exc}"), status_code=303)


@router.post("/characters/purge")
def characters_purge(trash_name: str = Form(...), confirm: str = Form("")) -> RedirectResponse:
    """彻底删除回收站里的角色（记忆库单独处理，默认不删）。"""
    if confirm != "yes":
        return RedirectResponse(_back(error="彻底删除需要确认"), status_code=303)
    try:
        bus_character_purge(trash_name)
        return RedirectResponse(_back(notice="已彻底删除角色目录"), status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(_back(error=f"{type(exc).__name__}: {exc}"), status_code=303)


__all__ = ["router"]
