"""仪表盘路由——系统概览 + 角色快捷行（§4.1 Dashboard）。

统计是外围展示功能：任一数据源失败都不该拖垮页面，所以整体包一层降级。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from loguru import logger

from aris.infra.settings import has_secret

from ..templates import render

if TYPE_CHECKING:
    from aris.core.connection.llm.config import LLMProvider
from aris.service.character import list as bus_character_list
from aris.service.core.llm.providers import load as bus_core_llm_providers_load
from aris.service.platforms import accounts as bus_platforms_accounts

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    """仪表盘首页。"""
    return render(
        request,
        "dashboard.html",
        {"stats": _gather_stats(), "pg_status": _pg_status()},
        active_page="dashboard",
    )


def _degraded_stats() -> dict[str, Any]:
    """统计全部不可用时的兜底（页面照常渲染，空态说明下一步）。"""
    return {
        "platforms": 0,
        "chat_count": 0,
        "cpu": "-",
        "memory": "-",
        "uptime": "-",
        "status": "-",
        "characters": [],
    }


def _pg_status() -> dict[str, Any]:
    """PG 来源诊断（失败时给空状态，不影响仪表盘）。"""
    from aris.service.store import pg_diagnose as bus_store_pg_diagnose

    if not bus_store_pg_diagnose.bound:
        return {}
    try:
        return dict(bus_store_pg_diagnose() or {})
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"PG 诊断失败：{exc}")
        return {}


def _gather_stats() -> dict[str, Any]:
    """收集仪表盘统计数据（失败宽容降级，不中断页面）。"""
    try:
        return _gather_stats_impl()
    except Exception as exc:  # noqa: BLE001 —— 展示层不能因统计失败而 500
        logger.warning(f"仪表盘统计收集失败: {exc}")
        return _degraded_stats()


def _gather_stats_impl() -> dict[str, Any]:
    """统计实际聚合逻辑（被 _gather_stats 容错包裹）。"""
    import datetime
    import time

    from aris.infra.settings import get_settings

    settings = get_settings()

    # 今日对话数（统计 jsonl 文件）
    today = datetime.date.today().isoformat()
    log_dir = settings.data_dir / "logs" / today
    chat_count = len(list(log_dir.glob("*.jsonl"))) if log_dir.exists() else 0

    # 平台账号数：消息平台属 S9，未装配时服务不存在（三态会抛 ServiceMissing），
    # 这里用 has_service 先探一下，避免每次打开首页刷一条 warning。

    platforms = len(bus_platforms_accounts() or []) if bus_platforms_accounts.bound else 0

    # CPU / 内存：psutil 不在依赖里，用 /proc 读（Linux 专用，失败给 "-"）
    cpu, memory = _read_load()

    # 运行时长：进程启动时间
    uptime = _format_uptime(time.monotonic() - _PROCESS_START)

    # 状态：LLM 配置是否可用（与 providers 页同口径）
    status = _provider_status()

    # 角色行：名字 / 模型 / 思考档位（未装配时为空）
    characters = _character_rows()

    return {
        "platforms": platforms,
        "chat_count": chat_count,
        "cpu": cpu,
        "memory": memory,
        "uptime": uptime,
        "status": status,
        "characters": characters,
    }


_PROCESS_START = __import__("time").monotonic()


def _read_load() -> tuple[str, str]:
    """从 /proc 读 CPU 使用率与内存占用（失败返回 "-"）。"""
    try:
        import pathlib

        stat = pathlib.Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0].split()
        values = [int(value) for value in stat[1:]]
        idle = values[3] + values[4]
        total = sum(values)
        cpu = f"{max(0, min(100, round((1 - idle / total) * 100)))}%"

        meminfo = pathlib.Path("/proc/meminfo").read_text(encoding="utf-8")
        info = {
            line.split(":")[0]: int(line.split()[1]) for line in meminfo.splitlines() if ":" in line
        }
        used_mb = (info.get("MemTotal", 0) - info.get("MemAvailable", 0)) // 1024
        return cpu, f"{used_mb} MiB"
    except OSError, ValueError, IndexError:
        return "-", "-"


def _format_uptime(seconds: float) -> str:
    """把秒数格式化成 1h 23m 7s。"""
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(f"{hours}h")
    if hours or minutes:
        parts.append(f"{minutes}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


def _provider_status() -> str:
    """LLM 配置状态：有可用提供方且密钥齐全 = 正常。"""

    cfg = bus_core_llm_providers_load()
    if cfg is None:
        return "-"
    providers = cfg.ordered_providers()
    if not providers:
        return "-"
    from urllib.parse import urlparse

    def _needs_key(item: LLMProvider) -> bool:
        host = (urlparse(item.base_url).hostname or "").lower()
        return host not in ("127.0.0.1", "localhost", "::1")

    if any(not _needs_key(p) or has_secret("llm", p.id, "api_key") for p in providers):
        return "✓"
    return "!"


def _character_rows() -> list[dict[str, str]]:
    """角色快捷行：默认模型 / 思考档位（S11 会换成真实会话状态）。"""

    default_model = ""
    cfg = bus_core_llm_providers_load()
    if cfg is not None:
        default_model = cfg.default_model or ""
    return [
        {
            "name": str(role.get("name") or role.get("cid") or ""),
            "model": default_model,
            "thinking": "off",
        }
        for role in bus_character_list() or []
    ]
