"""消息平台页（S9-T7）：账号卡片 + 状态 + 开关（对照 message-platforms.html 参考图）。

数据经总线 `platforms.status`（serve 不对外提供查询接口，§4.4 状态上报）；
配置读写走 `<data>/config/platforms.toml`（全局、不随档）。
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from loguru import logger

from ..templates import render

router = APIRouter()

# 状态 → (CSS 颜色变量, 中文标签)；与 §4.4 六档状态机一一对应
# 用内联 style 而非 dot-{{x}} 动态类：UnoCSS 静态提取不到动态类名（守门测试禁止）
STATUS_STYLE: dict[str, tuple[str, str]] = {
    "connected": ("var(--success, #16a34a)", "已连接"),
    "connecting": ("var(--warning, #d97706)", "连接中"),
    "reconnecting": ("var(--warning, #d97706)", "重连中"),
    "reauth_required": ("var(--warning, #f59e0b)", "需重登"),
    "failed": ("var(--danger, #dc2626)", "已断开"),
    "disabled": ("var(--faint, #9ca3af)", "已停用"),
}


@router.get("/message-platforms", response_class=HTMLResponse)
async def platforms_page(request: Request) -> HTMLResponse:
    """消息平台页：账号卡片网格（状态点 + 标签 + 开关）。"""
    from ...core import has_service

    accounts: list[dict] = []
    error: str | None = None
    if has_service("platforms.status"):
        from ...core import call

        try:
            accounts = call("platforms.status") or []
        except Exception as exc:  # noqa: BLE001 —— 页面不因状态查询失败而 500
            error = f"状态查询失败：{exc}"
    else:
        error = "platforms 模块未装配（serve 未运行？）"

    # 状态 → 样式映射（模板只管取）
    for account in accounts:
        default = ("var(--faint, #9ca3af)", "未知")
        color, label = STATUS_STYLE.get(account.get("status", ""), default)
        account["dot_color"] = color
        account["status_label"] = label

    return render(
        request,
        "message_platforms.html",
        {"accounts": accounts, "error": error},
        active_page="message-platforms",
    )


@router.post("/message-platforms/toggle", response_model=None)
async def platforms_toggle(
    account_id: str = Form(...),
    enabled: str = Form(""),
) -> RedirectResponse:
    """切换账号开关（写 platforms.toml：只改 enabled 字段，保留注释）。"""
    import tomlkit

    from ...infra.toml import config_path

    path = config_path("platforms.toml")
    if path is None or not path.is_file():
        return RedirectResponse("/message-platforms", status_code=303)
    doc = tomlkit.parse(path.read_text(encoding="utf-8"))
    want = enabled == "true"
    for raw in doc.get("accounts", []):
        if str(raw.get("id", "")) == account_id:
            raw["enabled"] = want
            logger.info(f"消息平台账号 {account_id} 开关 → {want}（重启生效）")
            break
    path.write_text(tomlkit.dumps(doc), encoding="utf-8")
    # 账号连接状态需重启生效（不承诺热重载）
    return RedirectResponse("/message-platforms", status_code=303)
