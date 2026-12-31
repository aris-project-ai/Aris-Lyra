"""配置档管理（S4 能力的 WebUI 侧，CLI 已有 `aris config profile`）。

能力对等（AGENTS §6「CLI 能力 ≥ WebUI」的反向要求：WebUI 有的 CLI 必须先有）——
create / use / rename / remove 四个动作全部走 `infra/profile.py`，不重复实现。

安全边界：
- `cfid` 只接受 `valid_cfid` 允许的形状（防路径穿越）；
- 当前活动档不可删除（会留下无档可用）；
- 默认档不可删除/重命名（seed 兜底）；
- 删除前要用户二次确认（模板侧 confirm）。
- 全部动作「需重启」生效（随档文件在进程启动时读取）。
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from loguru import logger

from ..templates import render

router = APIRouter()


@router.get("/settings/profiles", response_class=HTMLResponse)
async def profiles_page(request: Request) -> HTMLResponse:
    """配置档管理页：列表 + 新建 / 切换 / 重命名 / 删除。"""
    from ...infra import profile

    error: str | None = None
    try:
        infos = profile.list_profiles()
    except profile.ProfileError as exc:
        infos = []
        error = str(exc)

    return render(
        request,
        "profiles.html",
        {
            "profiles": infos,
            "config_root": str(profile.config_root()),
            "error": error,
            "saved": request.query_params.get("saved") == "1",
            "failed": request.query_params.get("error"),
        },
        active_page="settings",
    )


@router.post("/settings/profiles/new", response_model=None)
async def profiles_new(cfid: str = Form(...)) -> RedirectResponse:
    """新建配置档（播种该档的随档文件副本）。"""
    from ...infra import profile

    name = cfid.strip()
    if not profile.valid_cfid(name):
        return RedirectResponse("/settings/profiles?error=invalid_cfid", status_code=303)
    try:
        info = profile.create_profile(name)
        logger.info(f"配置档已创建：{info.cfid}")
    except profile.ProfileError as exc:
        logger.warning(f"创建配置档失败：{exc}")
        return RedirectResponse("/settings/profiles?error=create_failed", status_code=303)
    return RedirectResponse("/settings/profiles?saved=1", status_code=303)


@router.post("/settings/profiles/use", response_model=None)
async def profiles_use(cfid: str = Form(...)) -> RedirectResponse:
    """切换活动配置档（写 `active` 文件；重启后生效）。"""
    from ...infra import profile

    try:
        profile.use_profile(cfid.strip())
        logger.info(f"活动配置档切换为 {cfid}（需重启生效）")
    except profile.ProfileError as exc:
        logger.warning(f"切换配置档失败：{exc}")
        return RedirectResponse("/settings/profiles?error=use_failed", status_code=303)
    return RedirectResponse("/settings/profiles?saved=1", status_code=303)


@router.post("/settings/profiles/rename", response_model=None)
async def profiles_rename(old: str = Form(...), new: str = Form(...)) -> RedirectResponse:
    """重命名配置档（默认档不可改）。"""
    from ...infra import profile

    try:
        profile.rename_profile(old.strip(), new.strip())
        logger.info(f"配置档重命名：{old} → {new}")
    except profile.ProfileError as exc:
        logger.warning(f"重命名配置档失败：{exc}")
        return RedirectResponse("/settings/profiles?error=rename_failed", status_code=303)
    return RedirectResponse("/settings/profiles?saved=1", status_code=303)


@router.post("/settings/profiles/remove", response_model=None)
async def profiles_remove(cfid: str = Form(...)) -> RedirectResponse:
    """删除配置档（活动档与默认档拒绝）。"""
    from ...infra import profile

    try:
        profile.remove_profile(cfid.strip())
        logger.info(f"配置档已删除：{cfid}")
    except profile.ProfileError as exc:
        logger.warning(f"删除配置档失败：{exc}")
        return RedirectResponse("/settings/profiles?error=remove_failed", status_code=303)
    return RedirectResponse("/settings/profiles?saved=1", status_code=303)
