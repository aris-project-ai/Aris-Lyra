"""WebUI 管理后台——FastAPI 应用工厂。

定位为内部运维管理面板（非对话界面），默认绑定 0.0.0.0，密码鉴权必设。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from aris.core.bus.webui import probe as bus_webui_probe
from aris.core.bus.webui import start as bus_webui_start

from ..core.bus import knowledge as _knowledge_contract
from ..core.bus.behavior import skills as _skills_contract
from ..core.bus.core import audit as _audit_contract
from ..core.bus.core.llm import fetch as _llm_fetch_contract
from ..core.bus.core.llm import missing as _llm_missing_contract
from ..core.bus.core.llm import providers as _llm_providers_contract
from ..core.bus.store import vector as _store_vector_contract
from ..infra.branding import APP_NAME
from .auth import AuthMiddleware


def create_app() -> FastAPI:
    """创建并配置 FastAPI 应用实例。

    总线服务的注册由**组装根**负责（`aris serve` / `aris web` 都走
    `serve.assemble()`，测试走 `tests/conftest.py`）——本函数只搭 HTTP 层，
    不再自己 import 各模块：同一份「需要哪些服务」的清单散在多处必然漂移
    （见 docs/forAiDoc/SERVE.md 第 7 节）。依赖清单仍由本模块声明
    （:data:`REQUIRED_SERVICES`），交给 serve 的 `services` 步骤统一校验。
    """
    app = FastAPI(
        title=f"{APP_NAME} WebUI",
        docs_url=None,  # 管理后台不暴露 Swagger
        redoc_url=None,
    )

    # 安装 loguru SSE sink（必须在其他中间件之前）
    from .sse import install_loguru_sink

    install_loguru_sink()

    # 请求日志中间件（通过 loguru 记录，SSE 可捕获）
    from .middleware import RequestLoggingMiddleware

    app.add_middleware(RequestLoggingMiddleware)

    # 鉴权中间件
    app.add_middleware(AuthMiddleware)

    # 静态资源（UnoCSS + marked.js）
    static_dir = Path(__file__).parent / "static"
    static_dir.mkdir(exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    # 注册路由
    from .routes import (
        about,
        audit,
        backup,
        characters,
        chat,
        config,
        connections,
        dashboard,
        history,
        logs,
        memory,
        platforms,
        profile,
        providers,
        skeletons,
        skills,
        system,
        ui,
    )
    from .routes import knowledge as knowledge_route
    from .routes import (
        password as password_route,
    )

    app.include_router(dashboard.router)
    app.include_router(chat.router)
    app.include_router(about.router)
    app.include_router(ui.router)
    app.include_router(backup.router)
    app.include_router(password_route.router)
    app.include_router(audit.router)
    app.include_router(providers.router)
    app.include_router(connections.router)
    app.include_router(skills.router)
    app.include_router(knowledge_route.router)
    app.include_router(config.router)
    app.include_router(platforms.router)
    app.include_router(profile.router)
    app.include_router(system.router)
    app.include_router(logs.router)
    app.include_router(history.router)
    app.include_router(memory.router)
    app.include_router(characters.router)
    app.include_router(skeletons.router)

    # 登录/登出（不走鉴权中间件）
    from .routes import auth as auth_route

    app.include_router(auth_route.router)

    return app


# webui 依赖的总线服务清单（本模块声明；serve 的 `services` 步骤启动时校验）
REQUIRED_SERVICES = (
    _audit_contract.recent,
    _audit_contract.summary,
    _llm_providers_contract.load,
    _llm_providers_contract.add,
    _llm_providers_contract.delete,
    _llm_providers_contract.model_add,
    _llm_providers_contract.model_delete,
    _llm_fetch_contract.plan,
    _llm_fetch_contract.apply,
    _llm_missing_contract.list,
    _skills_contract.list,
    _skills_contract.detail,
    _skills_contract.create,
    _skills_contract.save,
    _skills_contract.delete,
    _knowledge_contract.ingest,
    _knowledge_contract.sources,
    _knowledge_contract.remove,
    _knowledge_contract.search,
    _knowledge_contract.reindex,
    _knowledge_contract.upload,
    _knowledge_contract.status,
    _store_vector_contract.count,
)


def port_in_use(host: str, port: int) -> bool:
    """端口是否已被占用（启动前的冲突检测，见 docs/forAiDoc/SERVE.md 第 4 节）。"""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return True
    return False


def _resolve_bind(host: str | None = None, port: int | None = None) -> tuple[str, int, str]:
    """解析监听地址：`<data>/config/webui.toml` → 免鉴权护栏；返回 (host, port, 警告文案)。"""
    from .conf import get_webui_config

    web_config = get_webui_config()
    from .auth import resolve_bind_host

    bind_host, warning = resolve_bind_host(host or web_config.host)
    return bind_host, int(port or web_config.port), warning


def probe_server() -> dict[str, Any]:
    """总线服务：WebUI 启动探针（只读，不创建应用、不占端口）。"""
    host, port, warning = _resolve_bind()
    return {
        "host": host,
        "port": port,
        "available": not port_in_use(host, port),
        "warning": warning,
    }


# 端口冲突时向上扫描的个数（SERVE.md §4 的代码常量）
_PORT_SCAN = 10

# 运行期地址文件（原子写；正常退出删除）
WEBUI_STATE_FILE = "webui.json"


def _free_port(host: str, start: int) -> int:
    """从 `start` 起向上扫，返回第一个可绑定的端口；扫满仍不行抛 RuntimeError。"""
    candidate = start
    for _ in range(_PORT_SCAN):
        if not port_in_use(host, candidate):
            return candidate
        candidate += 1
    raise RuntimeError(f"端口 {host}:{start}~{candidate - 1} 都被占用")


def _state_path() -> Path:
    from ..infra import paths

    return paths.state_dir() / WEBUI_STATE_FILE


def _write_state(host: str, port: int, version: str) -> None:
    """原子写 `<data>/state/webui.json`（先写临时文件再 rename）。"""
    import json
    import os
    from datetime import datetime

    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "addr": f"http://{host}:{port}",
        "pid": os.getpid(),
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "app_version": version,
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _remove_state() -> None:
    """正常退出删除地址文件（崩溃残留由读者按 pid + /api/health 判失效）。"""
    import contextlib

    with contextlib.suppress(OSError):
        _state_path().unlink(missing_ok=True)


def start_server(host: str | None = None, port: int | None = None) -> str:
    """总线服务：启动 WebUI 管理后台（**阻塞**，`aris web` 与 `aris serve` 共用）。

    端口被占时从配置端口向上扫 10 个（SERVE.md §4），不再拒绝启动；绑定成功后
    原子写 `<data>/state/webui.json`，正常退出删除。
    """
    import uvicorn
    from loguru import logger

    from .. import __version__

    bind_host, bind_port, warning = _resolve_bind(host, port)
    if warning:
        logger.warning(warning)
    actual_port = _free_port(bind_host, bind_port)
    if actual_port != bind_port:
        logger.warning(f"{bind_host}:{bind_port} 被占用，改用 {actual_port}")
    from .auth import is_password_configured, warn_legacy_password

    warn_legacy_password()
    app = create_app()
    if not is_password_configured():
        logger.warning("WebUI 运行在免鉴权模式：任何能访问该地址的请求都视为已登录")
    _write_state(bind_host, actual_port, __version__)
    try:
        logger.info(f"WebUI 启动：http://{bind_host}:{actual_port}")
        uvicorn.run(app, host=bind_host, port=actual_port, log_level="info", access_log=False)
    finally:
        _remove_state()
    return f"http://{bind_host}:{actual_port}"


def register() -> None:
    """注册 webui 的总线服务（由组装根按模块开关显式调用）。"""
    bus_webui_probe.bind(probe_server)
    bus_webui_start.bind(start_server)
