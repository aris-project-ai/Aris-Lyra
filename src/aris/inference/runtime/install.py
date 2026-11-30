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
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger

from ..backends.base import BackendSpec, VariantSpec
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

# `BackendSpec` / `VariantSpec` 归 `backends/base.py`：安装器只负责「按规格装」，
# 规格本身（哪个后端有几个变体、每个变体装什么包）是后端的知识。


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


def install_packages(target: RuntimePath, variant: VariantSpec) -> list[str]:
    """往 venv 里装变体声明的包，返回装了什么。

    索引优先级：变体自带的 `index_url`（llama.cpp 的 GPU wheel）> 用户配的镜像 > PyPI。
    变体索引是**必需**的（包只能在那个索引里找），所以它排在第一个 `--index-url`。
    """
    create_venv(target)
    cmd = [_uv(), "pip", "install", "--python", str(target.python)]
    if variant.index_url:
        cmd.extend(["--index-url", variant.index_url])
        mirror = _pip_index()
        if mirror:
            # 镜像作为**补充**索引：GPU wheel 只在官方索引里有，镜像给其余依赖加速
            cmd.extend(["--extra-index-url", mirror])
    else:
        mirror = _pip_index()
        if mirror:
            cmd.extend(["--index-url", mirror])
    cmd.extend(variant.packages)
    _run(cmd, env=_uv_env())
    return list(variant.packages)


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
    variant: str | None = None,
    version: str | None = None,
    root: Path | None = None,
    force: bool = False,
) -> dict[str, object]:
    """装一个后端变体（幂等）：已装且健康就直接返回，不重建。

    变体的包清单与自检项都从 `BackendSpec` 取，调用方不用另传 `imports`——
    少一个参数就少一处能写错的地方。
    """
    from ... import __version__

    resolved_variant = variant or spec.default_variant
    variant_spec = spec.variant(resolved_variant)

    ok, why = variant_available(resolved_variant)
    if not ok:
        raise ProvisionError(why, code="runtime.variant_unavailable")

    resolved_version = version or datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    target = path_for(spec.backend, resolved_variant, resolved_version, root=root)

    if not force and current_version(spec.backend, resolved_variant, root=root) == (
        resolved_version
    ):
        healthy, detail = verify(target, variant_spec.imports)
        if healthy:
            return {
                "created": False,
                "backend": spec.backend,
                "variant": resolved_variant,
                "version": resolved_version,
                "path": str(target.dir),
                "detail": detail,
            }

    fits, disk_detail = check_disk(target.root, variant_spec.estimated_mb)
    if not fits:
        raise ProvisionError(disk_detail, code="runtime.disk_full")

    logger.info(f"安装运行时 {spec.backend}/{resolved_variant} → {target.dir}")
    packages = install_packages(target, variant_spec)
    healthy, detail = verify(target, variant_spec.imports)
    if not healthy:
        raise ProvisionError(f"装完自检失败：{detail}", code="runtime.broken")

    manifest = RuntimeManifest(
        backend=spec.backend,
        variant=resolved_variant,
        version=resolved_version,
        python=WORKER_PYTHON,
        packages=packages,
        aris_version=__version__,
        installed_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    write_manifest(target, manifest)
    previous = switch_current(target)
    logger.success(f"运行时就绪：{spec.backend}/{resolved_variant}/{resolved_version}（{detail}）")
    return {
        "created": True,
        "backend": spec.backend,
        "variant": resolved_variant,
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
    "INSTALL_TIMEOUT_S",
    "WORKER_PYTHON",
    "BackendSpec",
    "create_venv",
    "install_backend",
    "install_packages",
    "uninstall_backend",
    "verify",
]
