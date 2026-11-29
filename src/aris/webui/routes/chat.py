"""WebChat 外壳（S2）：只做壳，消息渲染在 S11。

契约（`docs/process/v1.0.0-plan.md` §4.1 / `docs/forAiDoc/WEBUI.md` §4）：

- 与 Dashboard 同一外壳，切到 Chat 后侧栏换成角色列表；
- 顶部 **No sessions**：不做会话标签栏（拟人 + 单一会话，不回溯）；
- 消息流、工具组、输入区、QueueDock 全部随 S11 落地，这里只留空态。
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from ..templates import render

router = APIRouter()


@router.get("/chat", response_class=HTMLResponse)
async def chat_page(request: Request) -> HTMLResponse:
    """WebChat 外壳页（空态；S11 接消息流）。"""
    return render(
        request,
        "chat.html",
        {},
        active_page="chat",
        nav_view="chat",
    )
