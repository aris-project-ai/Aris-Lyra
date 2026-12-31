"""ONNX Runtime 后端（embedding）。

`worker_side.py` 跑在 worker venv 里（Python 3.13 + onnxruntime），**不 import aris**；
主进程侧的能力声明见 `backends/install_spec.py`。
"""

from __future__ import annotations

__all__: list[str] = []
