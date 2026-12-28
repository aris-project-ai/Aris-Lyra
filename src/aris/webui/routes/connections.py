"""统一连接页路由（§3.5 / §4.5 / S7-T6）。

搜索顺序页是本页的一个分类：读写 `<data>/config/search_engines.toml` 一律经
`search.engines.*` 总线服务（behavior 模块提供），路由不直接 import 业务模块。
布局对照 tmp/webui-reference/connections.html。
"""

from __future__ import annotations

import tomllib
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from aris.core.bus.behavior.search.engines import add as bus_behavior_search_engines_add
from aris.core.bus.behavior.search.engines import delete as bus_behavior_search_engines_delete
from aris.core.bus.behavior.search.engines import list as bus_behavior_search_engines_list
from aris.core.bus.behavior.search.engines import reorder as bus_behavior_search_engines_reorder
from aris.core.bus.behavior.search.engines import toggle as bus_behavior_search_engines_toggle
from aris.core.bus.types import JsonObject

from ..templates import render

router = APIRouter()


def _load_providers() -> tuple[list[dict[str, object]], str | None]:
    """读 providers.toml（只用于左侧连接列表；编辑仍走提供商页）。"""
    from aris.infra.toml import config_path

    path = config_path("providers.toml")
    if path is None or not path.exists():
        return [], None
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError, OSError:
        return [], "配置读取失败"
    entries = data.get("providers", {}).get("provider", [])
    providers = [
        {
            "id": e.get("id", ""),
            "name": e.get("name", ""),
            "api_format": e.get("api_format", ""),
            "model_count": len(e.get("models", [])),
        }
        for e in entries
        if isinstance(e, dict)
    ]
    return providers, None


def _load_search_engines() -> tuple[list[dict], str | None]:
    """经总线取搜索注册表（behavior 未装配时给「模块未启用」提示）。"""
    if not bus_behavior_search_engines_list.bound:
        return [], "行为模块未启用，搜索注册表不可用"
    rows = bus_behavior_search_engines_list() or []
    return [row for row in rows if isinstance(row, dict)], None


def _redirect(result: object) -> RedirectResponse:
    """按总线服务结果回跳搜索顺序页（失败带可读原因）。"""
    ok = isinstance(result, dict) and bool(result.get("ok"))
    if ok:
        return RedirectResponse(url="/connections?selected=search", status_code=303)
    message = ""
    if isinstance(result, dict):
        message = str(result.get("message") or "")
    if not message:
        message = "操作失败"
    url = f"/connections?selected=search&error={quote(message)}"
    return RedirectResponse(url=url, status_code=303)


@router.get("/connections", response_class=HTMLResponse)
async def connections_page(
    request: Request,
    selected: str | None = "search",
    error: str | None = None,
) -> HTMLResponse:
    """统一连接页：左侧连接列表 + 右侧设置面板（搜索顺序分类已落地）。"""
    providers, provider_error = _load_providers()
    search_engines, search_error = _load_search_engines()
    order = ",".join(str(row.get("id", "")) for row in search_engines)
    return render(
        request,
        "connections.html",
        {
            "providers": providers,
            "search_engines": search_engines,
            "search_order": order,
            "selected": selected,
            "error": error or provider_error or search_error,
        },
    )


# ---------- 搜索顺序页动作（全部经 search.engines.* 总线服务） ----------


@router.post("/connections/search/order", response_model=None)
async def search_order_save(order: str = Form(...)) -> RedirectResponse:
    """保存 fallback 顺序（逗号分隔，必须覆盖全部引擎）。"""
    ids = [part.strip() for part in order.split(",") if part.strip()]
    return _redirect(bus_behavior_search_engines_reorder(ids))


@router.post("/connections/search/toggle", response_model=None)
async def search_engine_toggle(id: str = Form(...)) -> RedirectResponse:
    """启用 / 禁用一个引擎（Bing 也可禁用）。"""
    return _redirect(bus_behavior_search_engines_toggle(id))


@router.post("/connections/search/delete", response_model=None)
async def search_engine_delete(id: str = Form(...)) -> RedirectResponse:
    """删除一个引擎（内置 Bing 不可删）。"""
    return _redirect(bus_behavior_search_engines_delete(id))


@router.post("/connections/search/add", response_model=None)
async def search_engine_add(
    id: str = Form(...),
    kind: str = Form(...),
    base_url: str = Form(""),
    server: str = Form(""),
    tool: str = Form(""),
) -> RedirectResponse:
    """新建用户引擎（Tavily 兼容 api / mcp）。"""
    payload: JsonObject = {
        "id": id,
        "kind": kind,
        "base_url": base_url,
        "server": server,
        "tool": tool,
    }
    return _redirect(bus_behavior_search_engines_add(payload))
