"""WebUI 密码修改（设置页）。

改完**强制登出**（清 cookie，跳 /login）——旧会话对应的是旧密码，不该继续有效。
写入的是哈希（`secrets.toml` 的 `ARIS_WEBUI_PASSWORD_HASH`），不落明文。
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ..templates import render

router = APIRouter()


@router.get("/settings/password", response_class=HTMLResponse)
async def password_page(request: Request) -> HTMLResponse:
    """修改密码页。"""
    return render(request, "password.html", {}, active_page="password")


@router.post("/settings/password", response_model=None)
def password_update(
    old: str = Form(""),
    new: str = Form(""),
    confirm: str = Form(""),
) -> RedirectResponse:
    """校验旧密码 → 写新哈希 → 强制登出。"""
    from ..auth import check_password, is_password_configured
    from ..secrets_store import write_password_hash

    # 已设密码时必须先验旧密码；免鉴权模式下允许直接设（此时本来就没有密码）
    if is_password_configured() and not check_password(old):
        return RedirectResponse("/settings/password?error=old", status_code=303)
    if not new or new != confirm:
        return RedirectResponse("/settings/password?error=mismatch", status_code=303)

    write_password_hash(new)
    # 强制登出：清 session cookie
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie("aris_session")
    return response


__all__ = ["router"]
