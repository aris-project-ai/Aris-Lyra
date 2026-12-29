"""behavior 模块 —— 行为编排。

对外暴露：
- BehaviorRuntime：进程级运行时（工具注册表 + 技能管理器 + agent loop）
- get_runtime / build_engine / peek_runtime / reset_runtime / assembly_error：
  运行期单例的构建、查看与重置（v0.4.4 W4 起归 behavior，serve 只转调）
- ToolRegistry：工具注册表（工具统一注册/执行入口）
- AgentLoop：agent loop（LLM ↔ 工具执行循环）
- register_builtin_tools：注册 behavior 自家内置工具
- register_declared_tools：探询收编各模块经 `<模块名>.ai_tools` 声明的工具
"""

from ..service.core.http import request as http_request_contract
from .loop import AgentLoop, LoopEvent, LoopEventType
from .registry import (
    RegisteredTool,
    ToolRegistry,
    register_declared_tools,
)
from .runtime import (
    BehaviorRuntime,
    assembly_error,
    build_engine,
    get_runtime,
    peek_runtime,
    reset_runtime,
)
from .tools import register_builtin_tools


def register() -> None:
    """注册 behavior 的模块级总线服务（由组装根按模块开关显式调用）。

    工具执行 / agent loop / skills.menu 由进程级运行时持有，随 `BehaviorRuntime`
    构造注册；这里补「不依赖运行时」的技能 CRUD 与搜索注册表服务。
    """
    from .mcp import register as register_mcp
    from .search.registry import register_search_services
    from .skills.manager import register_skills_services

    register_skills_services()
    register_search_services()
    register_mcp()


# behavior 依赖的外部总线服务（本模块声明；serve 的 `services` 步骤启动时统一核验）。
# 只列**别的模块**提供的：`tools.*` / `loop.*` / `skills.*` 是本模块自注册，不列。
REQUIRED_SERVICES: tuple[object, ...] = (http_request_contract,)

__all__ = [
    "REQUIRED_SERVICES",
    "AgentLoop",
    "BehaviorRuntime",
    "LoopEvent",
    "LoopEventType",
    "RegisteredTool",
    "ToolRegistry",
    "assembly_error",
    "build_engine",
    "get_runtime",
    "peek_runtime",
    "register_builtin_tools",
    "register_declared_tools",
    "reset_runtime",
]
