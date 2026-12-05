"""统一连接页路由（§3.5 / §4.5 / S7-T6）。

布局对照 tmp/webui-reference/connections.html。
"""

from __future__ import annotations

import tomllib

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from ..templates import render

router = APIRouter()


@router.get("/connections", response_class=HTMLResponse)
async def connections_page(request: Request, selected: str | None = None) -> HTMLResponse:
    """统一连接页：左侧提供商列表 + 右侧设置面板。"""
    from ..infra.toml import config_path

    providers: list[dict[str, object]] = []
    search_engines: list[dict[str, object]] = []
    error: str | None = None

    path = config_path("providers.toml")
    if path is not None and path.exists():
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
            entries = data.get("providers", {}).get("provider", [])
            providers = [
                {
                    "id": e.get("id", ""),
                    "name": e.get("name", ""),
                    "api_format": e.get("api_format", ""),
                    "model_count": len(e.get("models", [])),
                }
                for e in entries
            ]
        except tomllib.TOMLDecodeError, OSError:
            error = "配置读取失败"

    se_path = config_path("search_engines.toml")
    if se_path is not None and se_path.exists():
        try:
            with se_path.open("rb") as f:
                se_data = tomllib.load(f)
            engines = se_data.get("engines", [])
            search_engines = [
                {
                    "id": e.get("id", ""),
                    "kind": e.get("kind", "builtin"),
                    "enabled": e.get("enabled", True),
                }
                for e in engines
            ]
        except tomllib.TOMLDecodeError, OSError:
            pass

    return render(
        request,
        "connections.html",
        {
            "providers": providers,
            "search_engines": search_engines,
            "selected": selected,
            "error": error,
        },
    )
