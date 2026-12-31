"""系统操作路由（S8 T3）：重启（经总线触发，不 import serve）。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from aris.service.store import install_portable as bus_store_install_portable
from aris.service.store import pg_diagnose as bus_store_pg_diagnose
from aris.service.system import restart as bus_system_restart

from ..templates import render

router = APIRouter()


@router.get("/system/restarting", response_class=HTMLResponse)
async def restarting_page(request: Request) -> HTMLResponse:
    """重启遮罩页：轮询健康（本路由本身），恢复后自动跳回设置页。"""
    return render(request, "restarting.html", {}, active_page="config")


@router.post("/system/restart")
def restart(request: Request) -> JSONResponse:
    """触发重启：call("system.restart")（serve.assemble 装配时注册）。

    成功 = 进程被替换（本响应大概率发不出去）；失败 = OSError，给「请手动重启」。
    """

    if not bus_system_restart.bound:
        return JSONResponse(
            {"ok": False, "detail": "restart 服务未装配（serve 未运行？）"},
            status_code=503,
        )
    # call 不返回（进程被替换）；异常经总线原样上抛 → FastAPI 500 + 前端遮罩超时
    bus_system_restart()
    return JSONResponse({"ok": True})


@router.get("/system/pg-status")
def pg_status() -> JSONResponse:
    """PG 来源诊断（供状态条轮询）。"""
    if not bus_store_pg_diagnose.bound:
        return JSONResponse({"ready": False, "reason": "诊断服务未装配"}, status_code=503)
    return JSONResponse(bus_store_pg_diagnose())


@router.post("/system/pg-install")
def pg_install() -> JSONResponse:
    """后台单飞安装便携 PostgreSQL（只写 <data>/pg，不动 pgdata）。"""
    if not bus_store_install_portable.bound:
        return JSONResponse({"ok": False, "detail": "安装服务未装配"}, status_code=503)
    return JSONResponse(bus_store_install_portable())
