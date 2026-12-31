"""behavior.mcp —— 归属 behavior 的通用 MCP 客户端（一个客户端接所有 server）。

定位：官方 ``mcp`` SDK + 配置驱动 transport（stdio / streamable-http），SDK 跑在专属 owner 线程
（AstrBot owner-task 模式搬线程），对外只给**同步**调用。Exa 这类 MCP 型搜索端点不走手写适配，
直接配置接进来（第三程联网搜索依赖本模块）。

总线服务：
- ``behavior.tools.mcp.ai_tools`` —— agent 工具声明（`.ai_tools` 契约；触发连接 + 目录拉取，
  失败的 server 不连坐：状态进 ``behavior.mcp.status``，工具从声明里缺席）
- ``behavior.mcp.status`` —— 状态快照（供 serve 探针 / WebUI 工具页）

模块内部调用：``call_tool`` 供搜索引擎与工具闭包直接调用，不走总线；
MCP 目录换装经注入回调调用 ``ToolRegistry.sync_generation``（ToolRegistry 先建，MCP runtime 后建）。

配置：`<data>/config/mcp.toml`（server 表 + 三组超时 + 退避参数），密钥只写
环境变量名、值进 <data>/config/secrets.toml；缺文件 = 未接任何 server（零开销）。
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import Any

from loguru import logger

from aris.service.behavior.mcp import McpStatus
from aris.service.behavior.mcp import status as bus_behavior_mcp_status
from aris.service.behavior.tools.mcp import ai_tools as bus_behavior_tools_mcp_ai_tools

from ...infra.settings import get_settings
from .conf import McpConfig, McpServerConfig, get_mcp_config
from .runtime import McpRuntime, MCPToolError

_sync_holder: dict[str, Callable[..., dict[str, int]] | None] = {"fn": None}


def set_sync_generation(callback: Callable[..., dict[str, int]]) -> None:
    """由 BehaviorRuntime 注入世代同步回调（注册表先建，MCP runtime 后建）。"""
    _sync_holder["fn"] = callback


def _sync_from_behavior(specs: list[Any], *, owner: str) -> dict[str, int]:
    """把目录换装交给当前 behavior 运行时的 ToolRegistry。"""
    callback = _sync_holder["fn"]
    if callback is None:
        return {"registered": 0, "unregistered": 0}
    return callback(specs, owner=owner)


@lru_cache
def get_runtime() -> McpRuntime:
    """模块级唯一运行时（未配 server 时是零开销的空运行时）。"""
    settings = get_settings()
    return McpRuntime(get_mcp_config(), settings.data_dir, sync_generation=_sync_from_behavior)


def _tool_specs() -> list[Any]:
    """总线服务：agent 工具声明（`.ai_tools` 契约；触发连接触发冷启动）。

    接线失败的 server 不连坐：它缺席本次声明，状态面在 ``behavior.mcp.status`` 查。
    """
    runtime = get_runtime()
    if not runtime.status_snapshot()["configured"]:
        return []
    try:
        return runtime.catalog_specs()
    except Exception as exc:  # noqa: BLE001 —— 声明探询层宽容降级（连坐进失败清单）
        logger.warning(f"mcp: 目录声明失败（全量缺席本轮）：{exc}")
        return []


def call_tool(server: str, tool: str, arguments: dict) -> str:
    """执行一次 MCP 工具调用（文本归一化，失败抛 MCPToolError）。"""
    return get_runtime().call_tool_sync(server, tool, arguments)


def _status() -> McpStatus:
    """总线服务：状态快照（不触发连接）。"""
    return get_runtime().status_snapshot()


def register() -> None:
    """注册 behavior.mcp 的总线服务（由 behavior.register() 显式调用）。"""
    bus_behavior_tools_mcp_ai_tools.bind(_tool_specs)
    bus_behavior_mcp_status.bind(_status)


__all__ = [
    "MCPToolError",
    "McpConfig",
    "McpRuntime",
    "McpServerConfig",
    "call_tool",
    "get_mcp_config",
    "get_runtime",
    "set_sync_generation",
]
