"""inference 的总线门面：把模块内部状态收敛成 JSON 安全的只读事实。

边界（AGENTS §6）：这里**只做门面**——真正的下载 / 安装 / 加载在
`runtime/` / `catalog/` / `scheduler.py`。

服务清单（`aris services list` 为准）：`inference.status` / `inference.runtime.list` /
`inference.runtime.install` / `inference.runtime.remove` / `inference.hardware`。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from loguru import logger

from .conf import get_inference_config


def _dir_facts(path: Path) -> dict[str, Any]:
    """只读地描述一个目录：存在与否、条目数、占用字节数（不跟随符号链接）。"""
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
    """模块当前事实（只读）：目录、配置、CPU、已装运行时。

    **不触发**任何下载、安装、加载；GPU 探测是独立服务（`inference.hardware`），
    因为它会 fork 子进程，不该挂在每次状态查询上。
    """
    from ..infra import paths
    from .runtime.layout import list_installed, runtime_root

    cfg = get_inference_config()
    installed = list_installed()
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
        "runtimes": installed,
        "runtime_root": str(runtime_root()),
    }


def hardware() -> dict[str, Any]:
    """总线服务：硬件探测（GPU + 磁盘）。每次现探，不落盘。"""
    from ..infra import paths
    from .runtime.detect import detect_gpu, free_disk_mb

    gpu = detect_gpu()
    return {
        "gpu": gpu.as_dict(),
        "disk_free_mb": free_disk_mb(paths.runtime_dir()),
        "cpu": _cpu_facts(),
    }


def runtime_list() -> list[dict[str, Any]]:
    """总线服务：已安装的运行时三层清单。"""
    from .runtime.layout import list_installed

    return list_installed()


def runtime_install(
    backend: str,
    *,
    variant: str | None = None,
    version: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """总线服务：装一个推理后端变体（幂等；蓝绿切换）。

    `variant` 留空 = 用该后端的默认变体（`BackendSpec.default_variant`），
    不再把 "cpu" 糊死在签名里——llama.cpp 的默认变体与 ONNX 未必同名。
    """
    from .backends.install_spec import spec_for
    from .runtime.install import install_backend

    spec = spec_for(backend)
    return dict(install_backend(spec, variant=variant, version=version, force=force))


def runtime_remove(backend: str, *, variant: str | None = None) -> list[str]:
    """总线服务：卸载某个后端 × 变体的全部版本（变体留空 = 默认变体）。"""
    from .backends.install_spec import spec_for
    from .runtime.install import uninstall_backend

    spec = spec_for(backend)  # 未知后端 / 变体在这里就报错，不静默删目录
    resolved = variant or spec.default_variant
    spec.variant(resolved)
    return uninstall_backend(backend, resolved)


def model_add_recommended(model_id: str, *, progress: Any = None) -> dict[str, Any]:
    """下载并登记一个**推荐**模型（元信息自动写全，用户不用填）。

    这是「选中推荐模型 → 自动配好」的核心：推荐清单里已经有 dimension / pooling /
    前缀 / max_length，下载完直接写 `embedding.json` 与 `manifest.json`，
    用户只需要选一个模型名。

    顺序不可颠倒：**先下文件、再写 manifest**——manifest 存在即代表文件齐了，
    反过来会让半成品看起来像完整模型。
    """
    from .catalog import models, recommended
    from .download import DownloadPlan, check_space, download
    from .embedding_meta import write_meta

    item = recommended.find(model_id)
    if item is None:
        known = ", ".join(entry.model_id for entry in recommended.RECOMMENDED)
        raise ValueError(f"不是推荐模型：{model_id!r}（推荐清单：{known}）")
    if item.kind != "embedding":
        raise ValueError(f"{model_id} 不是 embedding 模型，不能作为向量模型使用")

    cfg = get_inference_config()
    entry = models.read_entry(model_id) or models.ModelEntry(
        id=item.model_id,
        display_name=item.display_name,
        repo=item.repo,
        license=item.license,
        verified=item.verified,
        notes=item.notes,
        capabilities=(item.kind,),
    )
    target = models.path_for(item.model_id)
    artifact_id = f"{item.format}-{item.quantization or 'default'}"
    artifact_dir = target.artifact_dir(artifact_id)

    files: list[models.ModelFile] = []
    for filename in item.files:
        dest = artifact_dir / filename
        plan = DownloadPlan(
            repo=item.repo,
            filename=filename,
            source=cfg.download_source,
            # 校验值来自上游 API（清单里写死的那份），**不来自镜像**
            sha256=item.sha256.get(filename, ""),
        )
        fits, detail = check_space(dest, 0)
        if not fits:
            raise RuntimeError(detail)
        result = download(
            plan,
            dest,
            mirror=cfg.download_mirror,
            offline=cfg.offline,
            on_progress=progress,
        )
        files.append(
            models.ModelFile(
                path=filename,
                sha256=str(result.get("sha256", "")),
                size=int(result.get("bytes", 0) or dest.stat().st_size),
            )
        )

    meta = item.embedding_meta()
    write_meta(artifact_dir, meta)

    artifact = models.Artifact(
        id=artifact_id,
        format=item.format,
        quantization=item.quantization,
        files=tuple(files),
        min_vram_mb=item.min_vram_mb,
        source_repo=item.repo,
    )
    # 同一 artifact 重下：替换而不是追加
    entry.artifacts = [a for a in entry.artifacts if a.id != artifact_id] + [artifact]
    entry.current_artifact = artifact_id
    models.write_entry(entry)

    if not cfg.default_embedding_model.strip():
        _set_default_embedding(model_id)

    logger.info(f"推荐模型已就位：{model_id}（{meta.effective_dimension} 维）")
    return {
        "model": model_id,
        "path": str(artifact_dir),
        "dimension": meta.effective_dimension,
        "pooling": meta.pooling,
        "files": [f.path for f in files],
    }


def _set_default_embedding(model_id: str) -> None:
    """把 `default_embedding_model` 写进 `inference.toml`（保留其余注释与键）。"""
    from ..infra import toml as toml_module

    path = toml_module.config_path("inference.toml")
    if path is None:
        raise RuntimeError("找不到 inference.toml：先跑一次 `aris serve` 播种配置")
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    replaced = False
    for index, line in enumerate(lines):
        if line.strip().startswith("default_embedding_model"):
            lines[index] = f'default_embedding_model = "{model_id}"'
            replaced = True
            break
    if not replaced:
        lines.append(f'default_embedding_model = "{model_id}"')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def estimate_vram_mb(model_id: str, artifact_id: str | None = None) -> int:
    """加载前估算显存占用：artifact 声明优先，否则按文件体积 × 1.2。

    **必须在加载前算**：预算不足要拒绝，不能等加载完才发现（S5 §7）。
    """
    from .catalog import models

    entry = models.read_entry(model_id)
    if entry is None:
        return 0
    artifact = entry.artifact(artifact_id or None)
    if artifact is None:
        return 0
    if artifact.min_vram_mb:
        return int(artifact.min_vram_mb)
    return int(artifact.total_bytes / (1024 * 1024) * 1.2)


def model_load(
    model_id: str,
    *,
    artifact_id: str | None = None,
    mode: str = "on_demand",
    forced: bool = False,
) -> dict[str, Any]:
    """总线服务：加载一个本地模型到内存（幂等）。"""
    from .scheduler import scheduler

    need_mb = estimate_vram_mb(model_id, artifact_id)
    model = scheduler().load(
        model_id,
        artifact_id or "",
        mode=mode,
        need_mb=need_mb,
        forced=forced,
    )
    return model.status()


def model_unload(model_id: str) -> bool:
    """总线服务：卸载一个本地模型。"""
    from .scheduler import scheduler

    return scheduler().unload(model_id)


def scheduler_snapshot() -> dict[str, Any]:
    """总线服务：调度视图（预算 / 已用 / 模型表）。"""
    from .scheduler import scheduler

    return scheduler().snapshot()


def model_add_custom(
    model_id: str,
    *,
    kind: str = "chat",
    display_name: str = "",
    repo: str = "",
    source: str = "",
    filename: str = "",
    local_path: str = "",
    quantization: str = "",
    sha256: str = "",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """添加**自定义**模型：从网络下载或从本地文件导入。

    与「推荐模型」的差别（S5 §4「模型不锁死」）：

    - 没有清单可依 → **推理元信息必须由调用方给全**（embedding 类的 pooling / 前缀等），
      拿不到的由 worker 加载后探测校正，**不猜默认值**；
    - 校验值可不给（本地文件通常没有上游校验），但给了就必须对得上。
    """
    from .catalog import models
    from .download import DownloadError, DownloadPlan, check_space, copy_into, download, verify_file
    from .embedding_meta import EmbeddingMeta, write_meta

    if not models.valid_model_id(model_id):
        raise ValueError(f"model id 非法：{model_id!r}（小写字母 / 数字 / . / - / _，1..64 位）")
    if kind not in ("chat", "embedding", "decision"):
        raise ValueError(f"未知模型类型 {kind!r}（chat / embedding / decision）")
    if bool(source) == bool(local_path):
        raise ValueError("source（网络下载）与 local_path（本地导入）必须二选一")

    cfg = get_inference_config()
    target = models.path_for(model_id)
    artifact_id = f"{(filename or local_path).rsplit('.', 1)[-1]}-{quantization or 'default'}"
    artifact_dir = target.artifact_dir(artifact_id)

    try:
        if source:
            plan = DownloadPlan(
                repo=source,
                filename=filename,
                source=cfg.download_source,
                sha256=sha256,
            )
            dest = artifact_dir / filename
            fits, detail = check_space(dest, 0)
            if not fits:
                raise RuntimeError(detail)
            result = download(plan, dest, mirror=cfg.download_mirror, offline=cfg.offline)
            size = int(result.get("bytes", 0) or dest.stat().st_size)
            actual_sha = str(result.get("sha256", ""))
        else:
            source_path = Path(local_path)
            dest = artifact_dir / source_path.name
            result = copy_into(source_path, dest)
            size = int(result["size"])
            actual_sha = sha256 or str(result["sha256"])
    except (DownloadError, RuntimeError) as exc:
        raise ValueError(str(exc)) from exc

    if sha256 and actual_sha and sha256 != actual_sha:
        okay, _detail = verify_file(dest, sha256)
        if not okay:
            raise ValueError("文件校验没通过：可能是本地文件损坏，或上游已更新")

    # embedding 类：元信息必须给全（拿不到的字段由加载后探测校正）
    if kind == "embedding":
        if not meta or not int(meta.get("dimension", 0) or 0):
            raise ValueError("embedding 模型必须提供 dimension（ONNX 输出维度）")
        try:
            write_meta(artifact_dir, EmbeddingMeta.from_dict(meta))
        except Exception as exc:
            raise ValueError(f"embedding 元信息非法：{exc}") from exc

    entry = models.read_entry(model_id) or models.ModelEntry(
        id=model_id,
        display_name=display_name or model_id,
        repo=source or repo,
        capabilities=(kind,),
    )
    artifact = models.Artifact(
        id=artifact_id,
        format=(filename or local_path).rsplit(".", 1)[-1],
        quantization=quantization,
        files=(models.ModelFile(path=dest.name, sha256=actual_sha, size=size),),
        source_repo=source or repo,
    )
    entry.artifacts = [a for a in entry.artifacts if a.id != artifact_id] + [artifact]
    entry.current_artifact = artifact_id
    models.write_entry(entry)
    logger.info(f"自定义模型已添加：{model_id}（{kind}，{artifact_id}）")
    return {
        "model": model_id,
        "kind": kind,
        "artifact": artifact_id,
        "path": str(artifact_dir),
        "bytes": size,
        "sha256": actual_sha,
    }


__all__ = [
    "estimate_vram_mb",
    "hardware",
    "model_add_custom",
    "model_add_recommended",
    "model_load",
    "model_unload",
    "runtime_install",
    "runtime_list",
    "runtime_remove",
    "scheduler_snapshot",
    "status",
]
