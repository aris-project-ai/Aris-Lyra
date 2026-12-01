"""运行时供给（S5 §3）：目录布局 / 安装 / 蓝绿切换 / 校验 / GPU 闸门。

- `layout.py`：`<runtime>/<backend>/<variant>/<version>/venv` + `current` 指针 + `runtime.json`；
- `detect.py`：GPU 与磁盘探测（**只作闸门、不落盘**）；
- `install.py`：`uv pip install` 装进隔离 venv，蓝绿切换、失败回退。

worker 统一 **Python 3.13**（主进程 3.15 装不了 onnxruntime / openvino）。
"""

from __future__ import annotations

from .detect import GpuInfo, check_disk, detect_gpu, free_disk_mb, variant_available
from .install import (
    WORKER_PYTHON,
    BackendSpec,
    install_backend,
    uninstall_backend,
    verify,
)
from .layout import (
    VARIANTS,
    ProvisionError,
    RuntimeManifest,
    RuntimePath,
    current_version,
    list_installed,
    path_for,
    read_manifest,
    runtime_root,
    switch_current,
    worker_run_dir,
    write_manifest,
)

__all__ = [
    "VARIANTS",
    "WORKER_PYTHON",
    "BackendSpec",
    "GpuInfo",
    "ProvisionError",
    "RuntimeManifest",
    "RuntimePath",
    "check_disk",
    "current_version",
    "detect_gpu",
    "free_disk_mb",
    "install_backend",
    "list_installed",
    "path_for",
    "read_manifest",
    "runtime_root",
    "switch_current",
    "uninstall_backend",
    "variant_available",
    "verify",
    "worker_run_dir",
    "write_manifest",
]
