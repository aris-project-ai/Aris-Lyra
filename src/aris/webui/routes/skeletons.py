"""WebUI 骨架页路由：本地模型 / 记忆 / 消息平台 / MCP（S5.5）。

四页只提供布局与空态，**数据接口在对应批次接**：

- `local_models` → S8（本地模型管理，接 `inference.page.overview`）
- `memory` → S10（记忆 / AMS）
- `message_platforms` → S9（消息平台接入）
- `mcp` → 接 `mcp.tools`（MCP 客户端已实现，只差页面）

现在一律渲染空列表，页面靠 `_state_empty.html` 给出「还没有 / 怎么开始」；
不编造数据、不占位假值（否则以后分不清哪些是真的）。
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from ..templates import render

router = APIRouter()


@router.get("/local-models", response_class=HTMLResponse)
def local_models(request: Request) -> HTMLResponse:
    """本地模型页（骨架）：模型列表为空，等 S8 接 `inference.page.overview`。"""
    return render(
        request,
        "local_models.html",
        {"models": []},
        active_page="local-models",
    )


@router.get("/memory", response_class=HTMLResponse)
def memory(request: Request) -> HTMLResponse:
    """记忆页（骨架）：角色与事件都为空，等 S10 接 AMS。"""
    return render(
        request,
        "memory.html",
        {"characters": [], "events": []},
        active_page="memory",
    )


@router.get("/message-platforms", response_class=HTMLResponse)
def message_platforms(request: Request) -> HTMLResponse:
    """消息平台页（骨架）：平台列表为空，等 S9 接平台适配。"""
    return render(
        request,
        "message_platforms.html",
        {"platforms": []},
        active_page="message-platforms",
    )


@router.get("/mcp", response_class=HTMLResponse)
def mcp(request: Request) -> HTMLResponse:
    """MCP 管理页（骨架）：server 列表为空，等接 `mcp.tools` 总线服务。"""
    return render(
        request,
        "mcp.html",
        {"servers": []},
        active_page="mcp",
    )
