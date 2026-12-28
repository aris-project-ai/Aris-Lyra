"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from aris.core.bus import service

if TYPE_CHECKING:
    from aris.core.bus.types import JsonObject


class McpServerState(TypedDict, total=False):
    """单个 MCP server 的状态面。"""

    status: str
    detail: str | None
    tools: int
    transport: str


class McpStatus(TypedDict):
    """`behavior.mcp.status` 状态快照。"""

    configured: int
    owner_alive: bool
    servers: dict[str, McpServerState]


@service
def call_tool(server: str, tool: str, arguments: JsonObject) -> str:
    """总线服务：执行一次 MCP 工具调用（文本归一化，失败抛 MCPToolError）。"""
    raise NotImplementedError


@service
def status() -> McpStatus:
    """总线服务：状态快照（不触发连接）。"""
    raise NotImplementedError


__all__ = [
    "McpServerState",
    "McpStatus",
    "call_tool",
    "status",
]
