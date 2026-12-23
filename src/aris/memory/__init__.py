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

from ..core import provide, subscribe

# memory 依赖的总线服务（本模块声明；serve 的 `services` 步骤启动时统一核验）
REQUIRED_SERVICES: tuple[str, ...] = (
    "store.connect",
    "store.ready",
    "store.vector.search",
    "store.vector.upsert",
    "store.vector.ensure_index",
    "character.list",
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
    from . import admin

    for name, fn in (
        ("memory.entries.list", admin.list_entries),
        ("memory.entries.get", admin.get_entry),
        ("memory.entries.search", admin.search_entries),
        ("memory.entries.recall", admin.recall_entries),
        ("memory.entries.patch", admin.patch_entry),
        ("memory.entries.stats", admin.statistics),
        ("memory.people.list", admin.list_people),
        ("memory.people.merge", admin.merge_people),
        ("memory.people.rename", admin.rename_person),
        ("memory.people.impression", admin.set_impression),
        ("memory.people.owner", admin.set_owner),
        ("memory.people.importance", admin.set_importance),
        ("memory.people.pin", admin.pin_person),
        ("memory.facts.update", admin.update_fact),
        ("memory.facts.remove", admin.remove_fact),
        ("memory.notes.list", admin.notes_list),
        ("memory.notes.read", admin.note_read),
        ("memory.notes.write", admin.note_write),
        ("memory.notes.delete", admin.note_delete),
        ("memory.owner_label", admin.owner_label),
        ("memory.admin.overview", admin.library_overview),
        ("memory.admin.migrate", admin.migrate),
        ("memory.admin.rebuild", admin.rebuild_vectors),
        ("memory.admin.convert", admin.convert),
        ("memory.admin.snapshot", admin.snapshot),
        ("memory.admin.snapshots", admin.snapshots),
        ("memory.admin.restore", admin.restore_snapshot),
        ("memory.admin.cleanup", admin.cleanup_retired),
        ("memory.admin.retired", admin.retired),
    ):
        provide(name, fn)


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
    provide("memory.status", service.status)
    provide("memory.start", service.start)
    provide("memory.libraries", service.libraries)
    provide("memory.libraries.create", create_library_service)
    provide("memory.inject_context", service.inject_context)
    provide("memory.library_for", service.library_for)
    provide("memory.library_location", service.library_location)
    # 维护调用的工具面（enabled=False，不进主对话）；T15 再并入主对话工具
    provide("memory.ai_tools", memory_tools)
    provide("memory.maintain.extract", extract_service)
    provide("memory.timeline.conversations", timeline_conversations)
    provide("memory.timeline.recompute", timeline_recompute)
    provide("memory.fallback_context", fallback_context)
    provide("memory.pending_recall", take_pending_recall)
    provide("memory.identity_tips", service.identity_tips)
    _register_admin()
    # 轮末维护窗口：chat 每轮结束发事件，两周记在这里判定（串行队列内同步）
    subscribe("chat.turn_finished", on_turn_finished)
    logger.debug("模块已装配：memory")


__all__ = ["REQUIRED_SERVICES", "register"]
