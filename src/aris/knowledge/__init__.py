"""knowledge 模块 —— 知识库（面向外部资料的独立 RAG 检索）。

定位与全部定案见 docs/forAiDoc/KNOWLEDGE-BASE.md。本模块只做业务：
**摄入（md / txt / html）→ 分块 → 入库 → 纯向量检索**；embedding 与数据库
设施一律经总线使用 `store/*`（依赖方向恒为 `knowledge → 总线 → store`）。

总线服务：
- ``knowledge.ingest`` —— 摄入文件或目录，返回逐文件结果
- ``knowledge.sources`` —— 列出已摄入文档
- ``knowledge.remove`` —— 软删一个文档及其块
- ``knowledge.search`` —— 纯向量检索（带来源标识）
- ``knowledge.reindex`` —— 建 HNSW 索引（幂等）
- ``knowledge.ai_tools`` —— agent 工具声明（壳在 `tools.py`，契约见 AGENTS.md §6）

启用开关：`<data>/config/modules.toml` 的 ``[modules] knowledge``（v0.4.4 W3 起）。
"""

from __future__ import annotations

from typing import Any

from aris.core.bus.behavior.tools.knowledge import ai_tools as bus_behavior_tools_knowledge_ai_tools
from aris.core.bus.knowledge import ingest as bus_knowledge_ingest
from aris.core.bus.knowledge import reindex as bus_knowledge_reindex
from aris.core.bus.knowledge import remove as bus_knowledge_remove
from aris.core.bus.knowledge import search as bus_knowledge_search
from aris.core.bus.knowledge import sources as bus_knowledge_sources
from aris.core.bus.knowledge import start as bus_knowledge_start
from aris.core.bus.knowledge import status as bus_knowledge_status
from aris.core.bus.knowledge import upload as bus_knowledge_upload

from ..core.bus.store import connect as _store_connect_contract
from ..core.bus.store import embed as _store_embed_contract
from ..core.bus.store.embed import dimension as _store_embed_dimension_contract
from ..core.bus.store.migrate import run as _store_migrate_run_contract
from ..core.bus.store.vector import count as _vector_count_contract
from ..core.bus.store.vector import dimension as _vector_dimension_contract
from ..infra.modules import module_enabled
from .conf import KnowledgeConfig, get_knowledge_config
from .service import KnowledgeError, KnowledgeService, get_service
from .tools import tool_specs

_service = get_service()


def register() -> None:
    """注册 knowledge 的总线服务并登记迁移（由组装根按模块开关显式调用）。

    可关模块的 `__init__.py` 只做定义 / re-export：`provide()` 与迁移登记都
    收在这里，否则关掉模块只 import 一下也会注册服务 / 建表（AGENTS §6）。
    """
    from . import migrations  # noqa: F401  —— 登记建表迁移

    bus_knowledge_ingest.bind(_service.ingest)
    bus_knowledge_sources.bind(_service.list_sources)
    bus_knowledge_remove.bind(_service.remove)
    bus_knowledge_search.bind(_service.search)
    bus_knowledge_reindex.bind(_service.ensure_index)
    bus_knowledge_upload.bind(_service.upload)
    bus_knowledge_status.bind(_service.status)
    # agent 工具声明（.ai_tools 契约）：behavior 装配时探询收编，见 core/tools.py
    bus_behavior_tools_knowledge_ai_tools.bind(tool_specs)
    bus_knowledge_start.bind(_start)


_register_hook = register  # 供组装根显式调用（见 serve.assemble）


def _start() -> dict[str, Any]:
    """总线服务：确保知识库 schema 与索引就绪（serve 启动步骤）。

    库不可用时**快速失败**（抛 KnowledgeError）：serve 按 optional 步骤记 warning
    并继续启动其余模块，不静默降级（见 docs/forAiDoc/SERVE.md 第 5 节）。
    """
    if not module_enabled("knowledge"):
        return {"enabled": False, "docs": 0, "chunks": 0}
    status = _service.status()
    if status.get("error"):
        raise KnowledgeError(f"知识库不可用：{status['error']}")
    _service.ensure_index()
    return {"enabled": True, "docs": status["docs"], "chunks": status["chunks"]}


# knowledge 依赖的总线服务（本模块声明；serve 的 `services` 步骤启动时统一核验）
REQUIRED_SERVICES = (
    _store_connect_contract,
    _store_embed_contract.run,
    _store_embed_dimension_contract,
    _store_migrate_run_contract,
    _vector_count_contract,
    _vector_dimension_contract,
)

__all__ = [
    "REQUIRED_SERVICES",
    "KnowledgeConfig",
    "KnowledgeError",
    "KnowledgeService",
    "get_knowledge_config",
    "get_service",
]
