"""关于页（S2 只做壳；功能与彩蛋表在 §4.23，S14 填）。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from ..templates import render

router = APIRouter()


@router.get("/about", response_class=HTMLResponse)
async def about_page(request: Request) -> HTMLResponse:
    """版本 / 源码地址 / 许可证（只读事实）。"""
    from ... import __version__

    return render(request, "about.html", {"version": __version__}, active_page="about")
