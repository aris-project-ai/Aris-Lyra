"""inference 的总线门面：把模块内部状态收敛成 JSON 安全的只读事实。

边界（AGENTS §6）：这里**只做门面**——真正的下载 / 安装 / 加载在
`runtime/` / `catalog/` / `scheduler.py`，T1 阶段它们还不存在。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .conf import get_inference_config

# 运行时目录（`<data>/runtime/`）与模型目录（`<data>/models/`）的解析走 infra，
# 不在这里硬编码路径（AGENTS §6「前端不承载业务逻辑 / 路径由 infra/paths 解析」）。


def _dir_facts(path: Path) -> dict[str, Any]:
    """只读地描述一个目录：存在与否、条目数、占用字节数（不递归统计符号链接）。"""
    if not path.is_dir():
        return {"path": str(path), "exists": False, "entries": 0, "bytes": 0}
    entries = 0
    total = 0
    for child in path.iterdir():
        entries += 1
        try:
            if child.is_file() and not child.is_symlink():
                total += child.stat().st_size
        except OSError:
            continue
    return {"path": str(path), "exists": True, "entries": entries, "bytes": total}


def _cpu_facts() -> dict[str, Any]:
    """CPU 事实：核数与默认线程数（核数一半、上限 8）。"""
    try:
        cores = os.cpu_count() or 1
    except NotImplementedError:
        cores = 1
    cfg = get_inference_config()
    threads = cfg.cpu_threads if cfg.cpu_threads > 0 else min(max(cores // 2, 1), 8)
    return {"cores": cores, "threads": threads}


def status() -> dict[str, Any]:
    """模块当前事实（只读）：目录、配置、CPU。

    **不触发**任何下载、安装、加载；GPU 探测留给 T2（探测只作闸门、不落盘）。
    """
    from ..infra import paths

    cfg = get_inference_config()
    return {
        "runtime": _dir_facts(paths.runtime_dir()),
        "models": _dir_facts(paths.models_dir()),
        "cpu": _cpu_facts(),
        "config": {
            "download_source": cfg.download_source,
            "offline": cfg.offline,
            "default_embedding_model": cfg.default_embedding_model,
            "embedding_batch_size": cfg.embedding_batch_size,
        },
    }


__all__ = ["status"]
