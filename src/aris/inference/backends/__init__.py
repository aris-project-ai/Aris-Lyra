"""推理后端适配器（S5 §3「子包」）。

v1 只支持内置后端：`llama_cpp`（chat）/ `onnx_runtime`（embedding）。`vllm_omni` 随
本地双工延后 v1.x。**不做用户自带后端**——custom worker 留给插件体系。

加载实现写在 `<backend>/worker_side.py`，只 import 在 worker venv 里成立的包；
主进程侧只拿 `BackendRequirements`。
"""

from __future__ import annotations

from .base import CAPABILITIES, FORMATS, BackendError, BackendRequirements, InferenceBackend
from .install_spec import known_backends, spec_for

__all__ = [
    "CAPABILITIES",
    "FORMATS",
    "BackendError",
    "BackendRequirements",
    "InferenceBackend",
    "known_backends",
    "spec_for",
]
