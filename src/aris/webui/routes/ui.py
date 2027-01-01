"""界面偏好路由：主题 / 强调色切换（S2）。

写 `<data>/state/ui.json`（前端偏好，不进模块 toml）；读完重定向回来源页。
契约见 `docs/process/v1.0.0-plan.md` §4.1。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..theme import ACCENT_CUSTOM, ACCENTS, THEMES, load_ui_preference, save_ui_preference

router = APIRouter()


@router.post("/ui/theme")
def update_theme(
    request: Request,
    theme: str = Form("system"),
    accent: str = Form("blue"),
    accent_custom: str = Form(""),
    next_path: str = Form("/"),
) -> RedirectResponse:
    """保存主题 / 强调色后回到来源页（只接受白名单值）。"""
    from ...infra.settings import get_settings

    settings = get_settings()
    safe_theme = theme if theme in THEMES else "system"
    safe_accent = accent if accent in (*ACCENTS, ACCENT_CUSTOM) else "blue"
    save_ui_preference(
        settings.data_dir,
        theme=safe_theme,
        accent=safe_accent,
        accent_custom=accent_custom.strip(),
    )
    # 只允许站内相对路径，防开放重定向
    target = next_path if next_path.startswith("/") and not next_path.startswith("//") else "/"
    return RedirectResponse(target, status_code=303)


@router.post("/ui/prefs")
def update_prefs(request: Request, payload: dict) -> dict:
    """设置页前端偏好持久化（show_raw_keys / 模块高级开关；S8 防污染纪律 1）。

    只写 `ui.json`，绝不写任何模块 toml。
    """
    from ...infra.settings import get_settings

    settings = get_settings()
    changes: dict[str, Any] = {}
    if "show_raw_keys" in payload:
        changes["show_raw_keys"] = bool(payload["show_raw_keys"])
    if "advanced_module" in payload:
        prefs = load_ui_preference(settings.data_dir)
        module = str(payload["advanced_module"])
        mods = [m for m in prefs.advanced_modules if m != module]
        if payload.get("open"):
            mods.append(module)
        changes["advanced_modules"] = mods
    merged = save_ui_preference(settings.data_dir, **changes)
    return {
        "ok": True,
        "show_raw_keys": merged.show_raw_keys,
        "advanced_modules": merged.advanced_modules,
    }
