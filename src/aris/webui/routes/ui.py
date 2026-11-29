"""界面偏好路由：主题 / 强调色切换（S2）。

写 `<data>/state/ui.json`（前端偏好，不进配置档）；读完重定向回来源页。
契约见 `docs/process/v1.0.0-plan.md` §4.1。
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..theme import ACCENT_CUSTOM, ACCENTS, THEMES, save_ui_preference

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
