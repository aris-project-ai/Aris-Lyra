"""memory 模块 —— Aris 自己的记忆（对外名 **AMS**）。

`Aris Memorate System`：`Aris` 归属、`Memorate` 是名、`System` 是品类。全称只作对外文案，
代码、CLI、配置与界面导航仍叫 `memory` /「记忆」。

定位不是检索工具，是**经历在角色身上留下的痕迹**：想起发生过的事、记得人、记得约定、
带着情绪和关系继续生活。它不是对话历史（历史是原文），也不是知识库（外部资料），
三者互相独立。

分层（详见 `docs/process/v1/S10-memory-character.md` §6）：

- `library/` —— 「库」这个概念：元信息自描述、物理隔离、逐库迁移；
- `backends/` —— 两个后端同一套接口：full（PG + pgvector）/ lite（SQLite + FTS5）；
- `recall/` —— 读路径：检索五步 + 注入四块；
- `facts/` —— 事实层：实体消歧 / 人物卡 / 平台身份；
- `maintain/` —— 写路径：事件抽取 / compact / 两周记（全在 chat 串行队列里跑）；
- `notes.py` / `timeline.py` —— 角色笔记、大会话时间轴。

**记忆库是角色的属性**，不是全局配置：一个角色绑一个库，`character.toml` 只存 `library_id`。
没有库 = `uninitialized`（不是关闭、不是错误），此时**不暴露记忆工具**，其余功能照常。
"""

from __future__ import annotations

from loguru import logger

from aris.core.bus.behavior.tools.memory import ai_tools as bus_behavior_tools_memory_ai_tools
from aris.core.bus.chat import turn_finished as bus_chat_turn_finished
from aris.core.bus.memory import fallback_context as bus_memory_fallback_context
from aris.core.bus.memory import identity_tips as bus_memory_identity_tips
from aris.core.bus.memory import inject_context as bus_memory_inject_context
from aris.core.bus.memory import library_for as bus_memory_library_for
from aris.core.bus.memory import library_location as bus_memory_library_location
from aris.core.bus.memory import pending_recall as bus_memory_pending_recall
from aris.core.bus.memory import start as bus_memory_start
from aris.core.bus.memory import status as bus_memory_status
from aris.core.bus.memory.libraries import create as bus_memory_libraries_create
from aris.core.bus.memory.libraries import list as bus_memory_libraries_list
from aris.core.bus.memory.maintain import extract as bus_memory_maintain_extract
from aris.core.bus.memory.timeline import conversations as bus_memory_timeline_conversations
from aris.core.bus.memory.timeline import recompute as bus_memory_timeline_recompute

from ..core.bus.character import list as _character_list_contract
from ..core.bus.store import connect as _store_connect_contract
from ..core.bus.store import ready as _store_ready_contract
from ..core.bus.store.vector import ensure_index as _vector_ensure_index_contract
from ..core.bus.store.vector import search as _vector_search_contract
from ..core.bus.store.vector import upsert as _vector_upsert_contract

# memory 依赖的总线服务（本模块声明；serve 的 `services` 步骤启动时统一核验）
REQUIRED_SERVICES: tuple[object, ...] = (
    _store_connect_contract,
    _store_ready_contract,
    _vector_search_contract,
    _vector_upsert_contract,
    _vector_ensure_index_contract,
    _character_list_contract,
)


def memory_tools() -> list:
    """本模块的 agent 工具声明:主对话人物卡工具 + 维护专用工具。

    维护工具 `enabled=False`(主对话看不到,只在维护会话经白名单放行);
    人物卡工具 `enabled=True`,受 `tools.toml` 开关控制。
    """
    from .maintain.tools import fortnightly_tools, maintenance_tools
    from .tools import main_face_tools

    return [*main_face_tools(), *maintenance_tools(), *fortnightly_tools()]


def _register_admin() -> None:
    """管理面服务：WebUI（以及后续 CLI）经总线读写记忆库，不直接 import 内部实现。"""
    from ..core.bus.memory import admin as admin_contract
    from ..core.bus.memory import entries, facts, notes, people
    from ..core.bus.memory import owner_label as owner_label_contract
    from . import admin

    entries.list.bind(admin.list_entries)
    entries.get.bind(admin.get_entry)
    entries.search.bind(admin.search_entries)
    entries.recall.bind(admin.recall_entries)
    entries.patch.bind(admin.patch_entry)
    entries.stats.bind(admin.statistics)
    people.list.bind(admin.list_people)
    people.merge.bind(admin.merge_people)
    people.rename.bind(admin.rename_person)
    people.impression.bind(admin.set_impression)
    people.owner.bind(admin.set_owner)
    people.importance.bind(admin.set_importance)
    people.pin.bind(admin.pin_person)
    facts.update.bind(admin.update_fact)
    facts.remove.bind(admin.remove_fact)
    notes.list.bind(admin.notes_list)
    notes.read.bind(admin.note_read)
    notes.write.bind(admin.note_write)
    notes.delete.bind(admin.note_delete)
    owner_label_contract.bind(admin.owner_label)
    admin_contract.overview.bind(admin.library_overview)
    admin_contract.migrate.bind(admin.migrate)
    admin_contract.rebuild.bind(admin.rebuild_vectors)
    admin_contract.convert.bind(admin.convert)
    admin_contract.snapshot.bind(admin.snapshot)
    admin_contract.snapshots.bind(admin.snapshots)
    admin_contract.restore.bind(admin.restore_snapshot)
    admin_contract.cleanup.bind(admin.cleanup_retired)
    admin_contract.retired.bind(admin.retired)


def register() -> None:
    """模块级注册（可关模块；serve.assemble 按开关显式调用）。"""
    from .library.create import create_library_service
    from .maintain.extract import extract_service
    from .maintain.fortnightly import on_turn_finished
    from .recall.spontaneous import fallback_context
    from .recall.state import take_pending_recall
    from .service import MemoryService
    from .timeline import conversations as timeline_conversations
    from .timeline import recompute_service as timeline_recompute

    service = MemoryService()
    bus_memory_status.bind(service.status)
    bus_memory_start.bind(service.start)
    bus_memory_libraries_list.bind(service.libraries)
    bus_memory_libraries_create.bind(create_library_service)
    bus_memory_inject_context.bind(service.inject_context)
    bus_memory_library_for.bind(service.library_for)
    bus_memory_library_location.bind(service.library_location)
    # 维护调用的工具面（enabled=False，不进主对话）；T15 再并入主对话工具
    bus_behavior_tools_memory_ai_tools.bind(memory_tools)
    bus_memory_maintain_extract.bind(extract_service)
    bus_memory_timeline_conversations.bind(timeline_conversations)
    bus_memory_timeline_recompute.bind(timeline_recompute)
    bus_memory_fallback_context.bind(fallback_context)
    bus_memory_pending_recall.bind(take_pending_recall)
    bus_memory_identity_tips.bind(service.identity_tips)
    _register_admin()
    # 轮末维护窗口：chat 每轮结束发事件，两周记在这里判定（串行队列内同步）
    bus_chat_turn_finished.subscribe(on_turn_finished)
    logger.debug("模块已装配：memory")


__all__ = ["REQUIRED_SERVICES", "register"]
