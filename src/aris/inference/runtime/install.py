"""运行时安装：用 `uv pip install` 在隔离 venv 里装后端（S5 §3「安装」）。

版本策略见 `docs/forAiDoc/DEPENDENCIES.md`：**worker 依赖只约束主版本范围，不锁精确版本**，
装最新兼容版并把实际版本写进 `runtime.json`。

蓝绿：新版本装进新目录 → 校验 → 原子切 `current` → 旧目录留一轮（S5 §3「更新与卸载」）。
本模块只做「装 / 校验 / 切」；谁该装什么由 `backends/` 声明。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger

from .detect import check_disk, detect_gpu, variant_available
from .layout import (
    ProvisionError,
    RuntimeManifest,
    RuntimePath,
    current_version,
    path_for,
    switch_current,
    write_manifest,
)

# worker 统一 Python 3.13（S5 §3「版本事实」）：llama.cpp 的 py3-none wheel、
# vLLM-Omni（<3.14）、onnxruntime（cp313 有 wheel）在这一版同时成立。
WORKER_PYTHON = "3.13"

# uv 下载超时（秒）：GB 级 wheel 首次下载很慢，但挂死不可接受
INSTALL_TIMEOUT_S = 1800

# 体积估算（MB）：装前磁盘检查用（S5 §14「体积账」）
ESTIMATED_MB: dict[str, int] = {
    "cpu": 200,
    "cu124": 1000,
    "rocm72": 1200,
    "vulkan": 300,
}


@dataclass(frozen=True, slots=True)
class BackendSpec:
    """一个后端要装什么（由 `backends/` 给出）。"""

    backend: str
    packages: tuple[str, ...]
    # 需要额外索引的包（如 llama-cpp-python 的 GPU wheel 索引）：变体 → 索引 URL
    extra_index: dict[str, str] = field(default_factory=dict)


def _uv() -> str:
    """找 uv 可执行文件（本项目一律用 uv 管依赖）。"""
    found = shutil.which("uv")
    if found is None:
        raise ProvisionError(
            "找不到 uv：本项目用 uv 管理运行时依赖，请先安装 uv（见 README）",
            code="runtime.uv_missing",
        )
    return found


def _run(cmd: list[str], *, env: dict[str, str] | None = None) -> str:
    """执行安装命令；失败抛带 stderr 尾部的可读错误。"""
    logger.debug("执行: " + " ".join(cmd))
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=INSTALL_TIMEOUT_S, env=env
        )
    except subprocess.TimeoutExpired as exc:
        raise ProvisionError(
            f"安装超时（{INSTALL_TIMEOUT_S}s）：{Path(cmd[0]).name}", code="runtime.install_timeout"
        ) from exc
    except OSError as exc:
        raise ProvisionError(f"无法执行 {cmd[0]}：{exc}", code="runtime.exec_failed") from exc
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = " / ".join(lines[-3:]) if lines else f"退出码 {proc.returncode}"
        raise ProvisionError(f"安装失败：{tail}", code="runtime.install_failed")
    return proc.stdout


def _uv_env() -> dict[str, str]:
    """worker venv 的 uv 环境：缓存与解释器目录全收进 `<data>/`。

    为什么连 `XDG_DATA_HOME` / `UV_PYTHON_INSTALL_DIR` 也改：只读 `~/.cache` /
    `~/.local` 的环境（含本机 sandbox）里，uv 默认要往主目录写临时文件，
    `uv venv` 会在建 venv 之前就失败。收进 `<data>/` 后换机也不需要这些目录。
    """
    from ...infra import paths

    data = paths.data_root()
    env = dict(os.environ)
    env.setdefault("UV_CACHE_DIR", str(data / ".uv-cache"))
    env.setdefault("XDG_CACHE_HOME", str(data / ".cache"))
    env.setdefault("XDG_DATA_HOME", str(data / ".local" / "share"))
    env.setdefault("UV_PYTHON_INSTALL_DIR", str(data / ".uv-python"))
    return env


def create_venv(target: RuntimePath) -> Path:
    """建空 venv（幂等：已存在则复用）。"""
    if target.python.is_file():
        return target.python
    target.dir.mkdir(parents=True, exist_ok=True)
    _run([_uv(), "venv", "--python", WORKER_PYTHON, str(target.venv)], env=_uv_env())
    if not target.python.is_file():
        raise ProvisionError(f"venv 建好了但没有解释器：{target.python}", code="runtime.broken")
    return target.python


def _pip_index() -> str:
    """pip 索引：配置优先，其次 `ARIS_INFERENCE_PIP_INDEX`；空 = PyPI 官方。

    为什么做成可配：国内直连 PyPI 常常几十秒一个请求，装一个后端能挂十几分钟。
    镜像只是换下载地址，装的包与版本约束完全一样（`DEPENDENCIES.md`）。
    """
    from ..conf import get_inference_config

    return (
        get_inference_config().pip_index.strip()
        or os.environ.get("ARIS_INFERENCE_PIP_INDEX", "").strip()
    )


def install_packages(target: RuntimePath, spec: BackendSpec) -> list[str]:
    """往 venv 里装 spec 声明的包，返回装了什么。"""
    create_venv(target)
    cmd = [_uv(), "pip", "install", "--python", str(target.python)]
    index = _pip_index()
    if index:
        cmd.extend(["--index-url", index])
    extra = spec.extra_index.get(spec.backend, "")
    if extra:
        cmd.extend(["--extra-index-url", extra])
    cmd.extend(spec.packages)
    _run(cmd, env=_uv_env())
    return list(spec.packages)


def verify(target: RuntimePath, imports: tuple[str, ...] = ()) -> tuple[bool, str]:
    """校验：目录在、解释器可执行、关键包能 import（S5 §3「校验与探测」）。

    不校验文件哈希——那是 `uv` 的职责，重复做只是拖慢安装。
    """
    if not target.python.is_file():
        return False, f"解释器不存在：{target.python}"
    checks = ["import sys"] + [f"__import__({name!r})" for name in imports] + ["print(sys.version)"]
    code = "; ".join(checks)
    try:
        out = _run([str(target.python), "-c", code], env=_uv_env())
    except ProvisionError as exc:
        return False, str(exc)
    return True, out.strip().splitlines()[-1] if out.strip() else "ok"


def install_backend(
    spec: BackendSpec,
    *,
    variant: str = "cpu",
    version: str | None = None,
    imports: tuple[str, ...] = (),
    root: Path | None = None,
    force: bool = False,
) -> dict[str, object]:
    """装一个后端（幂等）：已装且健康就直接返回，不重建。

    返回可 JSON 化的摘要，供 CLI / WebUI 共用。
    """
    from ... import __version__

    ok, why = variant_available(variant)
    if not ok:
        raise ProvisionError(why, code="runtime.variant_unavailable")

    resolved_version = version or datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    target = path_for(spec.backend, variant, resolved_version, root=root)

    if not force and current_version(spec.backend, variant, root=root) == resolved_version:
        healthy, detail = verify(target, imports)
        if healthy:
            return {
                "created": False,
                "backend": spec.backend,
                "variant": variant,
                "version": resolved_version,
                "path": str(target.dir),
                "detail": detail,
            }

    fits, disk_detail = check_disk(target.root, ESTIMATED_MB.get(variant, 500))
    if not fits:
        raise ProvisionError(disk_detail, code="runtime.disk_full")

    logger.info(f"安装运行时 {spec.backend}/{variant} → {target.dir}")
    packages = install_packages(target, spec)
    healthy, detail = verify(target, imports)
    if not healthy:
        raise ProvisionError(f"装完自检失败：{detail}", code="runtime.broken")

    manifest = RuntimeManifest(
        backend=spec.backend,
        variant=variant,
        version=resolved_version,
        python=WORKER_PYTHON,
        packages=packages,
        aris_version=__version__,
        installed_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    write_manifest(target, manifest)
    previous = switch_current(target)
    logger.success(f"运行时就绪：{spec.backend}/{variant}/{resolved_version}（{detail}）")
    return {
        "created": True,
        "backend": spec.backend,
        "variant": variant,
        "version": resolved_version,
        "path": str(target.dir),
        "previous": str(previous) if previous else None,
        "detail": detail,
        "gpu": detect_gpu().as_dict(),
    }


def uninstall_backend(backend: str, variant: str, *, root: Path | None = None) -> list[str]:
    """卸载某个后端 × 变体的全部版本；返回删掉的目录。"""
    from .layout import runtime_root

    base = (runtime_root() if root is None else root) / backend / variant
    if not base.is_dir():
        return []
    removed: list[str] = []
    link = base / "current"
    if link.is_symlink() or link.exists():
        link.unlink()
    for child in sorted(p for p in base.iterdir() if p.is_dir()):
        shutil.rmtree(child, ignore_errors=True)
        removed.append(str(child))
    if not any(base.iterdir()):
        base.rmdir()
    logger.info(f"已卸载运行时 {backend}/{variant}：{len(removed)} 个版本")
    return removed


__all__ = [
    "ESTIMATED_MB",
    "INSTALL_TIMEOUT_S",
    "WORKER_PYTHON",
    "BackendSpec",
    "create_venv",
    "install_backend",
    "install_packages",
    "uninstall_backend",
    "verify",
]
