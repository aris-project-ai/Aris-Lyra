"""消息平台页（S9-T7）：账号卡片 + 状态 + 开关（对照 message-platforms.html 参考图）。

数据经总线 `platforms.status`（serve 不对外提供查询接口，§4.4 状态上报）；
配置读写走 `<data>/config/platforms.toml`（全局、不随档）。
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from loguru import logger

from aris.service.platforms import login_poll as bus_platforms_login_poll
from aris.service.platforms import login_start as bus_platforms_login_start
from aris.service.platforms import login_verify as bus_platforms_login_verify
from aris.service.platforms import status as bus_platforms_status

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
    "paused": ("var(--warning, #d97706)", "已暂停（凭据保留）"),
    "stopped": ("var(--faint, #9ca3af)", "已停止"),
}


@router.get("/message-platforms", response_class=HTMLResponse)
async def platforms_page(request: Request) -> HTMLResponse:
    """消息平台页：账号卡片网格（状态点 + 标签 + 开关）。"""

    accounts: list[dict] = []
    error: str | None = None
    if bus_platforms_status.bound:
        try:
            accounts = bus_platforms_status() or []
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


@router.get("/message-platforms/login/start")
async def platforms_login_start(account: str = "") -> JSONResponse:
    """发起微信 ClawBot 扫码登录，返回二维码内容与安全状态视图。"""
    try:
        return JSONResponse(bus_platforms_login_start(account))
    except Exception as exc:  # noqa: BLE001 —— 页面不因登录失败而 500
        return JSONResponse({"account_id": account, "status": "error", "message": str(exc)})


@router.get("/message-platforms/login/poll")
async def platforms_login_poll(account: str = "") -> JSONResponse:
    """轮询一次扫码状态。"""
    return JSONResponse(bus_platforms_login_poll(account))


@router.post("/message-platforms/login/verify")
async def platforms_login_verify(account: str = Form(...), code: str = Form(...)) -> JSONResponse:
    """提交手机数字验证码（下一次轮询携带）。"""
    try:
        return JSONResponse(bus_platforms_login_verify(account, code))
    except ValueError as exc:
        return JSONResponse({"account_id": account, "status": "error", "message": str(exc)})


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


@router.post("/message-platforms/save", response_model=None)
async def platforms_save(
    request: Request,
) -> RedirectResponse:
    """新建 / 编辑账号（写 platforms.toml 的 [[accounts]]；密钥仍只在 secrets.toml）。"""
    import tomlkit

    from ...infra.toml import config_path

    form = await request.form()
    path = config_path("platforms.toml")
    if path is None:
        return RedirectResponse("/message-platforms", status_code=303)
    doc = tomlkit.parse(path.read_text(encoding="utf-8")) if path.is_file() else tomlkit.document()
    accounts = doc.get("accounts")
    if accounts is None:
        accounts = tomlkit.aot()
        doc["accounts"] = accounts

    pid = str(form.get("id", "")).strip()
    is_new = str(form.get("is_new", "")) == "1"
    existing = next((a for a in accounts if str(a.get("id", "")) == pid), None)
    if is_new and existing is not None:
        logger.warning(f"消息平台账号 {pid} 已存在，拒绝重复新建")
        return RedirectResponse("/message-platforms?error=duplicate", status_code=303)

    target = tomlkit.table() if existing is None else existing
    target["id"] = pid
    acc_type = str(form.get("type", "matrix"))
    if acc_type not in ("matrix", "weixin_clawbot"):
        return RedirectResponse("/message-platforms?error=type", status_code=303)
    target["type"] = acc_type
    target["name"] = str(form.get("name", "")).strip() or pid
    target["enabled"] = str(form.get("enabled", "")) == "true"
    target["cid"] = str(form.get("cid", "")).strip()
    if acc_type == "matrix":
        target["homeserver"] = str(form.get("homeserver", "")).strip()
        target["user_id"] = str(form.get("user_id", "")).strip()
        target["e2ee"] = str(form.get("e2ee", "")) == "true"
        target["offline_replay_minutes"] = int(str(form.get("offline_replay_minutes", "60")))
        target["max_media_bytes"] = int(str(form.get("max_media_bytes", "20971520")))
    if existing is None:
        accounts.append(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tomlkit.dumps(doc), encoding="utf-8")
    logger.info(f"消息平台账号 {pid} 已保存（重启后生效）")
    return RedirectResponse("/message-platforms?saved=1", status_code=303)


@router.post("/message-platforms/delete", response_model=None)
async def platforms_delete(account_id: str = Form(...)) -> RedirectResponse:
    """删除账号（§6 引用检查：被角色 platform_ids 引用时拒绝——当前由 character 侧校验）。"""
    import tomlkit

    from ...infra.toml import config_path

    path = config_path("platforms.toml")
    if path is None or not path.is_file():
        return RedirectResponse("/message-platforms", status_code=303)
    doc = tomlkit.parse(path.read_text(encoding="utf-8"))
    accounts = doc.get("accounts")
    if accounts is not None:
        doc["accounts"] = [a for a in accounts if str(a.get("id", "")) != account_id]
    path.write_text(tomlkit.dumps(doc), encoding="utf-8")
    logger.info(f"消息平台账号 {account_id} 已删除")
    return RedirectResponse("/message-platforms", status_code=303)
