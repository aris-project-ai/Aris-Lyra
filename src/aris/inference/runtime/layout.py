"""运行时目录布局（S5 §3「目录」）。

```text
<data>/runtime/
  <backend>/<variant>/<version>/venv/
  <backend>/<variant>/current -> <version>
  <backend>/<variant>/<version>/runtime.json
  run/<worker>.sock
```

**与 S5 §3 的差别**：文档示意图只画了一个 `current`；多后端并存时一个指针不够，
故 `current` 落在 `<backend>/<variant>/` 下（每个后端 × 变体各一个）。返回给用户看的
是「这个后端 × 变体当前用哪个版本」，语义不变。

`<data>/runtime/` 属可重建层（已进 `infra/paths.py` 的 `REBUILDABLE_PATHS`）。
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

# 变体名用 wheel 索引名，与 llama-cpp-python 的 GPU 索引一致（S5 §3「安装」）
VARIANTS: tuple[str, ...] = ("cpu", "cu124", "rocm72", "vulkan")

# runtime.json 文件名（蓝绿切换后仍留在版本目录里，作为「这一版装了什么」的事实）
MANIFEST_FILE = "runtime.json"


class ProvisionError(RuntimeError):
    """运行时供给失败：`code` 落在 `runtime.*` 命名空间。"""

    code = "runtime.error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        if code is not None:
            self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class RuntimePath:
    """一个后端 × 变体 × 版本在磁盘上的位置。"""

    root: Path
    backend: str
    variant: str
    version: str

    @property
    def base(self) -> Path:
        """`<runtime>/<backend>/<variant>`。"""
        return self.root / self.backend / self.variant

    @property
    def dir(self) -> Path:
        """`<runtime>/<backend>/<variant>/<version>`。"""
        return self.base / self.version

    @property
    def venv(self) -> Path:
        """`.../<version>/venv`。"""
        return self.dir / "venv"

    @property
    def python(self) -> Path:
        """运行时解释器。"""
        return self.venv / "bin" / "python"

    @property
    def manifest(self) -> Path:
        """`.../<version>/runtime.json`。"""
        return self.dir / MANIFEST_FILE

    @property
    def current(self) -> Path:
        """`<runtime>/<backend>/<variant>/current` 符号链接。"""
        return self.base / "current"


def runtime_root() -> Path:
    """`<data>/runtime/`（路径解析集中在 infra，这里只转发）。"""
    from ...infra import paths

    return paths.runtime_dir()


def worker_run_dir() -> Path:
    """worker socket / pid 所在目录（`<runtime>/run`）。"""
    return runtime_root() / "run"


def path_for(backend: str, variant: str, version: str, *, root: Path | None = None) -> RuntimePath:
    """构造某个版本的位置（不创建目录）。"""
    return RuntimePath(
        root=runtime_root() if root is None else root,
        backend=backend,
        variant=variant,
        version=version,
    )


def current_version(backend: str, variant: str, *, root: Path | None = None) -> str | None:
    """当前 `current` 指向哪个版本；没有则 None。"""
    base = (runtime_root() if root is None else root) / backend / variant
    link = base / "current"
    if not link.is_symlink() and not link.exists():
        return None
    try:
        return Path(os.readlink(link)).name if link.is_symlink() else link.name
    except OSError as exc:
        logger.warning(f"读取 {link} 失败：{exc}")
        return None


def list_installed(*, root: Path | None = None) -> list[dict[str, Any]]:
    """列出已安装的运行时（按 backend / variant / version 三层）。"""
    base_root = runtime_root() if root is None else root
    found: list[dict[str, Any]] = []
    if not base_root.is_dir():
        return found
    for backend_dir in sorted(p for p in base_root.iterdir() if p.is_dir() and p.name != "run"):
        for variant_dir in sorted(p for p in backend_dir.iterdir() if p.is_dir()):
            current = current_version(backend_dir.name, variant_dir.name, root=base_root)
            # 跳过 `current` 符号链接：它指向某个版本，不是版本本身
            versions = [p for p in variant_dir.iterdir() if p.is_dir() and not p.is_symlink()]
            for version_dir in sorted(versions):
                if not (version_dir / "venv").is_dir():
                    continue
                found.append(
                    {
                        "backend": backend_dir.name,
                        "variant": variant_dir.name,
                        "version": version_dir.name,
                        "path": str(version_dir),
                        "current": version_dir.name == current,
                        "broken": not _looks_healthy(version_dir),
                    }
                )
    return found


def _looks_healthy(version_dir: Path) -> bool:
    """校验三件事（S5 §3「校验与探测」）：目录在、解释器可执行、runtime.json 可读。"""
    python = version_dir / "venv" / "bin" / "python"
    if not python.is_file() or not os.access(python, os.X_OK):
        return False
    manifest = version_dir / MANIFEST_FILE
    if not manifest.is_file():
        return False
    try:
        json.loads(manifest.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return False
    return True


def switch_current(target: RuntimePath, *, keep_previous: bool = True) -> Path | None:
    """原子切换 `current` 到 target，返回被替换掉的旧版本目录（可保留一轮）。

    蓝绿更新（S5 §3「更新与卸载」）：新版本装进新目录 → 校验 → 切指针 → 旧目录留一轮。
    符号链接的原子性靠「先建临时名再 `os.replace`」。
    """
    target.base.mkdir(parents=True, exist_ok=True)
    previous: Path | None = None
    if target.current.is_symlink():
        try:
            previous = (target.base / os.readlink(target.current)).resolve()
        except OSError:
            previous = None
    tmp = target.base / ".current.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(target.version, target_is_directory=True)
    os.replace(tmp, target.current)
    logger.info(f"运行时已切换：{target.backend}/{target.variant} → {target.version}")
    if previous is not None and not keep_previous:
        shutil.rmtree(previous, ignore_errors=True)
    return previous


@dataclass
class RuntimeManifest:
    """`runtime.json` 的内容（S5 §3「安装」）。"""

    backend: str
    variant: str
    version: str
    python: str
    packages: list[str] = field(default_factory=list)
    aris_version: str = ""
    installed_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        """JSON 安全视图。"""
        return {
            "backend": self.backend,
            "variant": self.variant,
            "version": self.version,
            "python": self.python,
            "packages": list(self.packages),
            "aris_version": self.aris_version,
            "installed_at": self.installed_at,
        }


def write_manifest(target: RuntimePath, manifest: RuntimeManifest) -> Path:
    """写 `runtime.json`（原子写）。"""
    target.dir.mkdir(parents=True, exist_ok=True)
    tmp = target.manifest.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target.manifest)
    return target.manifest


def read_manifest(target: RuntimePath) -> dict[str, Any] | None:
    """读 `runtime.json`；缺失或损坏返回 None。"""
    try:
        return json.loads(target.manifest.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return None


__all__ = [
    "MANIFEST_FILE",
    "VARIANTS",
    "ProvisionError",
    "RuntimeManifest",
    "RuntimePath",
    "current_version",
    "list_installed",
    "path_for",
    "read_manifest",
    "runtime_root",
    "switch_current",
    "worker_run_dir",
    "write_manifest",
]
