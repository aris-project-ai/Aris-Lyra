"""memory 的总线服务实现体（骨架）。

目前只有两个：`memory.status`（WebUI / `aris serve` 探针用）与 `memory.start`（serve 步骤）。
库的打开 / 绑定 / 迁移随 T2 / T3 落地，这里先守住**「没有库是正常状态」**这条语义——
`uninitialized` 不是关闭、不是错误，记忆工具不暴露，其余功能照常。
"""

from __future__ import annotations

from typing import Any

from loguru import logger


class MemoryService:
    """记忆模块的服务门面（进程级单例，由 `register()` 建并 provide）。"""

    def status(self) -> dict[str, Any]:
        """`memory.status`：模块开关 + 库数量 + 已绑定角色数。

        **不连库、不遍历库目录**——探针要便宜（serve 的 `services` 步骤会调它）。
        库列表由 T2 的 `library.list` 负责，那是另一条按需路径。
        """
        from ..infra.modules import module_enabled

        if not module_enabled("memory"):
            return {"enabled": False, "libraries": 0, "bound": 0}
        return {"enabled": True, "libraries": 0, "bound": 0}

    def start(self) -> str:
        """`memory.start`：按角色绑定打开记忆库（幂等）。

        只打开**已被角色绑定**的库，不遍历全部库、不做全量迁移——避免启动期长事务
        （MEMORY.md §10「迁移时机」）。库还没实现，故此处只做探测与报告。
        """
        info = self.status()
        if not info.get("enabled", True):
            return "已关闭"
        if not info.get("libraries"):
            return "尚无记忆库（创建角色时选择新建 / 复用）"
        logger.debug("记忆模块启动完成")
        return f"{info['libraries']} 个库"


__all__ = ["MemoryService"]
