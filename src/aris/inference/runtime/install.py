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


def _fetch_github_wheel(
    index_url: str, package: str, constraint: str, *, dest_dir: Path
) -> Path | None:
    """从官方索引页挑一个 wheel，**经镜像下载到本地**再装。

    为什么不能直接让 uv 装：索引页里的链接是绝对 `github.com/.../releases/download/`
    地址，uv 会照着直连下载，与 `--index-url` 指向哪无关。没有网络加速时这一步必失败，
    所以改成「我们自己按配置（含镜像）下载 wheel，再把本地文件交给 uv」。

    挑法：只接受 `py3-none` 的预编译包（sdist 要 CMake，本机 CMake 是坏的），平台标签
    必须匹配当前机器，版本必须满足约束。
    """
    import re
    import urllib.request

    from ...infra.mirrors import current_download_url

    page = index_url.rstrip("/")
    if not page.endswith(package):
        page = f"{page}/{package}/"
    try:
        with urllib.request.urlopen(page, timeout=60) as resp:
            html = resp.read().decode("utf-8", "replace")
    except OSError as exc:
        logger.warning(f"读取 wheel 索引失败（{page}）：{exc}")
        return None

    platform_tag = _current_platform_tag()
    underscored = package.replace("-", "_")
    # 索引里的 href 形如 `...whl#sha256=<64 hex>`：**校验值来自官方索引页**，
    # 不来自镜像——镜像只搬字节，信任链仍是官方的（与 components.py 的口径一致）。
    pattern = re.compile(
        rf'href="([^"]*{re.escape(underscored)}-(\d+\.\d+\.\d+)-py3-none-'
        rf'{platform_tag}\.whl)(?:#sha256=([0-9a-f]{{64}}))?"'
    )
    candidates: list[tuple[tuple[int, ...], str, str, str]] = []
    for href, version, digest in pattern.findall(html):
        if not _satisfies(version, constraint):
            continue
        key = tuple(int(part) for part in version.split("."))
        candidates.append((key, version, href, digest))
    if not candidates:
        logger.warning(f"索引里没有匹配的 wheel（{package} {constraint} / {platform_tag}）")
        return None

    _, version, href, expected_sha = max(candidates)
    url = href
    if url.startswith("/") or not url.startswith("http"):
        url = f"{page.rstrip('/')}/{url.lstrip('./')}"
    url = current_download_url(url)

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / Path(url.split("?")[0]).name
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    logger.info(f"下载 wheel {package} {version} → {dest}")
    tmp = dest.with_suffix(".part")
    try:
        with urllib.request.urlopen(url, timeout=300) as resp, tmp.open("wb") as fh:
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        logger.warning(f"下载 wheel 失败（{url}）：{exc}")
        return None
    if expected_sha:
        digest = _sha256_of(tmp)
        if digest != expected_sha:
            tmp.unlink(missing_ok=True)
            logger.error(
                "wheel 校验失败（镜像未字节一致？）："
                f"期望 {expected_sha[:12]}…，实际 {digest[:12]}…"
            )
            return None
    tmp.replace(dest)
    return dest


def _sha256_of(path: Path) -> str:
    """算文件 sha256（分块，不整包进内存）。"""
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _current_platform_tag() -> str:
    """当前机器的 wheel 平台标签（只支持 Linux 两个架构，见 infra/components.py）。"""
    from ...infra.components import platform_key

    return {
        "linux-64": "manylinux2014_x86_64.manylinux_2_17_x86_64",
        "linux-aarch64": "manylinux2014_aarch64.manylinux_2_17_aarch64",
    }[platform_key()]


def _satisfies(version: str, constraint: str) -> bool:
    """粗略版本约束判定（只支持 `>=X,<Y` 这种本项目自己写的形式）。"""
    import re

    def _key(text: str) -> tuple[int, ...]:
        return tuple(int(part) for part in re.findall(r"\d+", text)[:3]) or (0,)

    got = _key(version)
    for clause in constraint.split(","):
        clause = clause.strip()
        if not clause:
            continue
        for op in (">=", "<=", "==", ">", "<"):
            if clause.startswith(op):
                want = _key(clause[len(op) :])
                if op == ">=" and not got >= want:
                    return False
                if op == "<=" and not got <= want:
                    return False
                if op == "==" and got != want:
                    return False
                if op == ">" and not got > want:
                    return False
                if op == "<" and not got < want:
                    return False
                break
    return True


def install_packages(target: RuntimePath, variant: VariantSpec) -> list[str]:
    """往 venv 里装变体声明的包，返回装了什么。

    GitHub 托管的 wheel（`variant.github_wheel`）**先按镜像取回本地**再交给 uv：
    索引页里的链接是绝对 github 地址，uv 会照它直连，与 `--index-url` 指向无关——
    没有加速时这一步必失败（实测：直连超时，`v6.gh-proxy.com` 1.8 s 通）。

    索引优先级：变体自带的 `index_url` > 用户配的镜像 > PyPI。
    """
    create_venv(target)
    remaining = list(variant.packages)
    local_wheels: list[Path] = []
    for name, constraint in variant.github_wheel:
        wheel = _fetch_github_wheel(
            variant.index_url,
            name,
            constraint,
            dest_dir=target.root / ".wheels",
        )
        if wheel is None:
            # 拿不到就退回「让 uv 自己想办法」：不因为加速不可用把整条路堵死
            logger.warning(f"{name} 的预编译 wheel 未取到，交给 uv 自行解析")
            continue
        local_wheels.append(wheel)
        remaining = [pkg for pkg in remaining if not pkg.startswith(name)]

    cmd = [_uv(), "pip", "install", "--python", str(target.python)]
    if variant.index_url and not local_wheels:
        cmd.extend(["--index-url", variant.index_url])
        mirror = _pip_index()
        if mirror:
            cmd.extend(["--extra-index-url", mirror])
    else:
        mirror = _pip_index()
        if mirror:
            cmd.extend(["--index-url", mirror])
    cmd.extend(str(wheel) for wheel in local_wheels)
    cmd.extend(remaining)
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

    # 离线模式：缺什么直接报错，不静默联网（S5 §3「离线」）
    from ..conf import get_inference_config

    cfg = get_inference_config()
    if cfg.offline:
        raise ProvisionError(
            "离线模式：不会自动下载运行时。请先关闭 offline 或手动安装后再试",
            code="runtime.offline",
        )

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
