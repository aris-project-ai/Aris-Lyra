"""memory 的总线服务实现体。

目前提供的服务：

- `memory.status` —— 模块开关 + 库数量 + 已绑定角色数（serve 探针 / WebUI 用）；
- `memory.start` —— serve 步骤：只打开**已被角色绑定**的库（不遍历、不全量迁移）；
- `memory.libraries` —— 列全部记忆库（lite + full），WebUI 库管理页用。
- `memory.inject_context` —— 常驻四块注入文本（chat 每轮取，失败降级空串）；

守住**「没有库是正常状态」**这条语义：`uninitialized` 不是关闭、不是错误，
记忆工具不暴露，其余功能照常（`MEMORY.md` §1.1）。
"""

from __future__ import annotations

from typing import Any

from loguru import logger


class MemoryService:
    """记忆模块的服务门面（进程级单例，由 `register()` 建并 provide）。"""

    def status(self) -> dict[str, Any]:
        """`memory.status`：模块开关 + 库数量 + 已绑定角色数。

        lite 库扫目录即可；full 库要连 PG 才能数，所以**尽力而为**：store 可用就补上，
        不可用就只报 lite 并记 debug（探针不因 PG 没起而失败）。
        完整库列表走 `memory.libraries`，那是另一条按需路径。
        """
        from ..infra.modules import module_enabled

        if not module_enabled("memory"):
            return {"enabled": False, "libraries": 0, "bound": 0}
        from .library import layout

        libraries = len(layout.list_sqlite_files())
        libraries += self._full_library_count()
        bound = self._bound_count()
        return {"enabled": True, "libraries": libraries, "bound": bound}

    def libraries(self) -> list[dict[str, Any]]:
        """`memory.libraries`：全部记忆库（lite 扫目录、full 扫 schema）。

        PG 不可用时只返回 lite 库并记 warning，**不报错**——
        只用 lite 的用户不该因为没装 PG 就看到一片红。
        """
        from .library import discovery

        conn = None
        try:
            from ..core import call

            with call("store.connect") as borrowed:
                conn = borrowed
                metas = discovery.list_all_libraries(conn=conn)
        except Exception as exc:  # noqa: BLE001 —— PG 不可用只影响 full 库可见性
            logger.warning(f"列出 full 记忆库失败，只显示 lite：{exc}")
            metas = discovery.list_all_libraries(conn=None)
        return [self._meta_dict(meta) for meta in metas]

    def start(self) -> str:
        """`memory.start`：报告记忆库与绑定概况（幂等）。

        库在**首次使用时按需打开**（`library/registry.py`），启动阶段不遍历、不做全量迁移，
        避免启动期长事务（`MEMORY.md` §10「迁移时机」）；cid→库的绑定读取随角色系统（T16）。
        """
        info = self.status()
        if not info.get("enabled", True):
            return "已关闭"
        if not info.get("libraries"):
            return "尚无记忆库（创建角色时选择新建 / 复用）"
        logger.debug(f"记忆模块启动完成：{info['libraries']} 个库，{info['bound']} 个角色已绑定")
        return f"{info['libraries']} 个库，{info['bound']} 个角色已绑定"

    def inject_context(
        self,
        cid: str,
        *,
        library_id: str | None = None,
        speaker_entity_id: str | None = None,
        now: Any = None,
    ) -> str:
        """`memory.inject_context`：常驻四块注入文本；任何失败 → 空串 + warning。

        cid→library 绑定读取随角色系统（T16）补齐；当前按 `library_id` 直接取库，
        没传或取不到即降级空串。绝不抛错阻断对话（§6.1 降级口径）。
        """
        if not library_id:
            logger.debug(f"注入跳过：cid={cid} 未绑定记忆库（T16 前按 library_id 直取）")
            return ""
        try:
            from ..core import call
            from .conf import get_memory_config
            from .library.registry import open_library
            from .recall.inject import build_inject_text

            cfg = get_memory_config()
            with call("store.connect") as conn, open_library(library_id, conn=conn) as backend:
                if backend is None:
                    logger.debug(f"注入跳过：记忆库 {library_id} 不存在或未初始化")
                    return ""
                return build_inject_text(
                    backend, cid, cfg, now=now, speaker_entity_id=speaker_entity_id
                )
        except Exception as exc:  # noqa: BLE001 —— 注入失败只降级，绝不阻断对话
            logger.warning(f"记忆注入失败（cid={cid}），跳过本轮注入：{type(exc).__name__}: {exc}")
            return ""

    def library_for(self, cid: str) -> str | None:
        """`memory.library_for`：cid → 绑定的记忆库 id。

        绑定写在 `character.toml`（`MEMORY.md` §1.1）；角色载体还没有这个字段时
        返回 None（`uninitialized`，不是错误）。T16 补全绑定读写。
        """
        from ..core import call, has_service

        if not has_service("character.list"):
            return None
        try:
            for role in call("character.list") or []:
                role_cid = role.get("cid") if isinstance(role, dict) else getattr(role, "cid", None)
                if role_cid != cid:
                    continue
                if isinstance(role, dict):
                    return role.get("library_id")
                return getattr(role, "library_id", None)
        except Exception as exc:  # noqa: BLE001 —— 绑定读不到按未绑定处理
            logger.debug(f"读取角色记忆库绑定失败（{cid}）：{exc}")
        return None

    def store_compact(self, cid: str, content: str, *, occurred_from: Any = None) -> bool:
        """`memory.maintain.store_compact`：把 compact 摘要落成记忆条目（不向量化）。

        记忆库未绑定 / 不存在时记 debug 并返回 False——压缩本身归 chat，不因记忆缺席失败。
        """
        from datetime import UTC, datetime

        from ..core import call
        from .backends.base import EntryRow
        from .library.registry import open_library

        if not content.strip():
            return False
        library_id = self.library_for(cid)
        if not library_id:
            logger.debug(f"角色 {cid} 未绑定记忆库，compact 摘要只留在会话历史")
            return False
        moment = occurred_from or datetime.now(UTC)
        with call("store.connect") as conn, open_library(library_id, conn=conn) as backend:
            if backend is None:
                return False
            backend.insert_entries(
                [
                    EntryRow(
                        entry_id="",
                        cid=cid,
                        preset="mid",  # compact 不参与 w_eff 排序，preset 只是 NOT NULL 的填充
                        kind="compact",
                        content=content,
                        occurred_from=moment,
                        last_reinforced_at=moment,
                        schema_version="compact-v1",
                    )
                ]
            )
            if backend.backend == "lite":
                backend._conn.commit()
            else:
                conn.commit()
        return True

    # ------------------------------------------------------------------ 内部

    def _full_library_count(self) -> int:
        """数 PG 里的 full 记忆库；store 不可用 / PG 没起时返回 0（只记 debug）。

        先看 `store.db_status` 再决定要不要借连接：PG 没跑时直接去借会白等
        连接池超时（默认 5 秒），探针就不"便宜"了。
        """
        from ..core import call, has_service

        if not has_service("store.connect") or not has_service("store.db_status"):
            return 0
        try:
            db = call("store.db_status") or {}
            if not db.get("running"):
                return 0
            from .library import discovery

            with call("store.connect") as conn:
                return len(discovery.list_full_libraries(conn))
        except Exception as exc:  # noqa: BLE001 —— 探针不因 PG 不可用而失败
            logger.debug(f"统计 full 记忆库失败（PG 不可用？）：{exc}")
            return 0

    def _bound_count(self) -> int:
        """有多少角色绑定了记忆库（读 `character.toml`，不查库）。"""
        from ..core import call, has_service

        if not has_service("character.list"):
            return 0
        try:
            roles = call("character.list") or []
        except Exception as exc:  # noqa: BLE001 —— 角色模块缺失不该让记忆探针失败
            logger.debug(f"读取角色列表失败：{exc}")
            return 0
        return sum(
            1
            for role in roles
            if (
                role.get("library_id")
                if isinstance(role, dict)
                else getattr(role, "library_id", None)
            )
        )

    @staticmethod
    def _meta_dict(meta: Any) -> dict[str, Any]:
        return {
            "library_id": meta.library_id,
            "name": meta.name,
            "backend": meta.backend,
            "label": meta.label(),
            "embedding_model": meta.embedding_model,
            "embedding_dim": meta.embedding_dim,
            "created_at": meta.created_at.isoformat() if meta.created_at else None,
        }


__all__ = ["MemoryService"]
