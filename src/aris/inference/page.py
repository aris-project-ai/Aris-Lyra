"""页面数据接口（S5 §11 / T9）：**只给数据模型，不做页面**。

页面结构由开发者设计（`docs/process/assets/local-models-2026-11-18.png`），本模块只回答
「这台机器能跑什么、装了什么、现在在跑什么」，字段名与状态取值定死，页面照着渲染即可。

**一次调用给全量**：卡片网格 + 运行时行 + 硬件行 + 推荐清单，前端不必自己拼五次请求；
详情按需再查 `inference.runtime.list` 等细分服务。

状态取值（S5 §11「状态行要能区分」）：

- `not_downloaded`：清单里有、文件没下；
- `downloaded`：文件齐了但不在内存；
- `ready`：在内存、可用；
- `busy`：在内存、正被一次请求占用；
- `loading` / `unloading`：过渡态；
- `failed`：加载失败或崩溃超限。
"""

from __future__ import annotations

from typing import Any

STATE_NOT_DOWNLOADED = "not_downloaded"
STATE_DOWNLOADED = "downloaded"
STATE_READY = "ready"
STATE_BUSY = "busy"
STATE_LOADING = "loading"
STATE_UNLOADING = "unloading"
STATE_FAILED = "failed"


def _artifact_view(entry: Any, artifact: Any) -> dict[str, Any]:
    """一个量化版本的数据视图（含「下没下」与「是不是当前」）。"""
    from .catalog import models

    directory = models.path_for(entry.id).artifact_dir(artifact.id)
    downloaded = directory.is_dir() and any(directory.iterdir())
    return {
        "id": artifact.id,
        "format": artifact.format,
        "quantization": artifact.quantization,
        "bytes": artifact.total_bytes,
        "downloaded": downloaded,
        "current": artifact.id == (entry.current_artifact or artifact.id),
        "backends": list(entry.backends_of(artifact)),
        "min_vram_mb": artifact.min_vram_mb,
    }


def _model_state(entry: Any, loaded: dict[str, Any] | None, artifacts: list[dict[str, Any]]) -> str:
    """把「清单 + 调度器」合成一个状态字符串。"""
    if loaded is not None:
        state = str(loaded.get("state", ""))
        if state == "failed":
            return STATE_FAILED
        if state == "busy":
            return STATE_BUSY
        if state == "unloading":
            return STATE_UNLOADING
        if state == "loading":
            return STATE_LOADING
        return STATE_READY
    return STATE_DOWNLOADED if any(a["downloaded"] for a in artifacts) else STATE_NOT_DOWNLOADED


def models_overview() -> list[dict[str, Any]]:
    """模型卡片列表：清单 × 下载状态 × 内存状态。"""
    from .catalog import models
    from .scheduler import scheduler

    try:
        loaded = {item["model"]: item for item in scheduler().status()}
    except Exception:  # noqa: BLE001 —— 页面接口不该因为调度器没起来就 500
        loaded = {}

    cards: list[dict[str, Any]] = []
    for entry in models.list_entries():
        artifacts = [_artifact_view(entry, artifact) for artifact in entry.artifacts]
        current = next((a for a in artifacts if a["current"]), None)
        live = loaded.get(entry.id)
        cards.append(
            {
                "id": entry.id,
                "name": entry.display_name or entry.id,
                "kind": entry.kind,
                "capabilities": list(entry.capabilities),
                "license": entry.license,
                "verified": entry.verified,
                "notes": entry.notes,
                "state": _model_state(entry, live, artifacts),
                "artifacts": artifacts,
                "current_artifact": current["id"] if current else "",
                "backend": (current["backends"][0] if current and current["backends"] else ""),
                "vram_mb": int(live.get("vram_mb", 0)) if live else 0,
                "forced": bool(live.get("forced", False)) if live else False,
                "idle_s": float(live.get("idle_s", 0.0)) if live else 0.0,
            }
        )
    return cards


def overview() -> dict[str, Any]:
    """页面一次性要的全部数据（模型卡片 / 运行时 / 硬件 / 推荐 / 预算）。"""
    from ..infra import paths
    from .catalog import recommended
    from .runtime.detect import detect_gpu, free_disk_mb
    from .runtime.layout import list_installed, runtime_root
    from .scheduler import scheduler

    try:
        schedule = scheduler().snapshot()
    except Exception:  # noqa: BLE001
        schedule = {
            "budget_mb": 0,
            "used_mb": 0,
            "queue_max": 0,
            "idle_unload_min": 0,
            "models": [],
        }

    gpu = detect_gpu()
    return {
        "models": models_overview(),
        "runtimes": list_installed(),
        "runtime_root": str(runtime_root()),
        "recommended": [
            {
                "model_id": item.model_id,
                "display_name": item.display_name,
                "kind": item.kind,
                "license": item.license,
                "verified": item.verified,
                "dimension": item.dimension,
            }
            for item in recommended.RECOMMENDED
        ],
        "hardware": {
            "gpu": gpu.as_dict(),
            "disk_free_mb": free_disk_mb(paths.runtime_dir()),
        },
        "scheduler": schedule,
    }


__all__ = [
    "STATE_BUSY",
    "STATE_DOWNLOADED",
    "STATE_FAILED",
    "STATE_LOADING",
    "STATE_NOT_DOWNLOADED",
    "STATE_READY",
    "STATE_UNLOADING",
    "models_overview",
    "overview",
]
