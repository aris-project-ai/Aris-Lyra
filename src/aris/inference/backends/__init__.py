"""推理后端适配器（S5 §3「子包」/ S5b §12）。

**术语两层**：

- **推理后端** = 执行框架：`llama_cpp`（chat）/ `onnx_runtime`（embedding）；
  `vllm_omni` 随本地双工延后 v1.x；`openvino` 作为 ONNX 的变体存在（不是独立后端）。
- **变体** = 同一框架下按硬件区分的产物：ONNX 的 `cpu` / `cuda` / `openvino` / `directml`
  （包名不同），llama.cpp 的 `cpu` / `cu124` / `rocm72` / `vulkan`（索引不同）。

**为什么变体在安装期决定**：EP 与 CUDA 编译版本都是**编进 wheel 的**，运行期换不了。
实测标准 `onnxruntime` 只带 CPU EP——`get_all_providers()` 认得 19 个名字，
`get_available_providers()` 只有一个。

**不做用户自带后端**（S5 §3）：custom worker 留给插件体系，v1 只保留接口位置。
"""

from __future__ import annotations

from .base import (
    CAPABILITIES,
    FORMATS,
    BackendError,
    BackendSpec,
    InferenceBackend,
    VariantSpec,
)
from .install_spec import BACKENDS, known_backends, known_variants, spec_for, variant_spec

__all__ = [
    "BACKENDS",
    "CAPABILITIES",
    "FORMATS",
    "BackendError",
    "BackendSpec",
    "InferenceBackend",
    "VariantSpec",
    "known_backends",
    "known_variants",
    "spec_for",
    "variant_spec",
]
