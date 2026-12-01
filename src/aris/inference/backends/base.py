"""后端适配器接口（S5 §3「子包」/ §4「模型目录与下载」）。

**术语两层**（S5 §3）：

- **推理后端** = 执行框架：`llama_cpp` / `onnx_runtime` / `vllm_omni`（v1.x）/ `openvino`（预留）；
- **变体** = 同一框架下按硬件区分的产物：`cpu` / `cu124` / `openvino` / `directml`。

**为什么变体与后端分开**：ONNX Runtime 的 EP（执行提供器）是**包内置**的——
`onnxruntime` 只带 CPU EP，`onnxruntime-gpu` 才带 CUDA EP，`onnxruntime-openvino`
带 OpenVINO EP。所以「用哪个 EP」在安装期就决定了，不能运行期自由切换。
实测（1.32.0）：`get_all_providers()` 认得 19 个 EP 名，`get_available_providers()`
只有 `CPUExecutionProvider`——**能识别 ≠ 可用**，必须按可用列表选。

v1 只支持内置后端；用户自带后端留到插件体系（S5 §3「v1 不做用户自带后端」）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

# 模型能力（S5 §4「能力来源」）：双工 v1.x 才用，v1.0 只实现前三个
CAPABILITIES: tuple[str, ...] = (
    "chat",
    "embedding",
    "decision",
    "full_duplex",  # v1.x
    "tools",
    "vision",
    "audio",
)

# artifact 格式（S5 §4「四层」）：决定能被哪些后端加载
FORMATS: tuple[str, ...] = ("gguf", "safetensors", "onnx")


class BackendError(RuntimeError):
    """后端层错误：`code` 落在 `model.*` / `device.*` 命名空间。"""

    code = "model.error"

    def __init__(self, message: str, *, code: str | None = None, retryable: bool = False) -> None:
        if code is not None:
            self.code = code
        self.retryable = retryable
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class VariantSpec:
    """一个后端变体要装什么（变体 = 按硬件区分的产物）。

    **包里有什么决定了能跑什么**：ONNX 的 EP、llama.cpp 的 CUDA 编译版本都在 wheel 里，
    所以变体必须在**安装期**选定，运行期只做「从可用列表里挑」。
    """

    # 要装的 pip 包（**只约束主版本范围**，见 DEPENDENCIES.md）
    packages: tuple[str, ...]
    # 装完要能 import 的顶层模块名（自检用）
    imports: tuple[str, ...]
    # 额外 wheel 索引（llama.cpp 的 GPU 变体要；ONNX 的变体是不同包名，不需要）
    index_url: str = ""
    # 该索引里的 wheel **实际托管在 GitHub Releases**：需要我们先按镜像下载再本地安装，
    # 否则 uv 会照着索引里的绝对 github 地址直连（与 --index-url 无关）。
    # 元素 = (包名, 版本约束)，与 `packages` 里同名条目对应。
    github_wheel: tuple[tuple[str, str], ...] = ()
    # 该变体预期可用的硬件类别（探测闸门用）：cpu / cuda / rocm / openvino / directml
    device: str = "cpu"
    # 体积估算（MB）：装前磁盘检查
    estimated_mb: int = 200


@dataclass(frozen=True, slots=True)
class BackendSpec:
    """一个推理后端：支持哪些格式 / 有哪些变体 / 提供什么能力。"""

    backend: str
    # 变体名 → 装什么。第一个变体是默认变体。
    variants: dict[str, VariantSpec] = field(default_factory=dict)
    # 支持的 artifact 格式
    formats: tuple[str, ...] = ("gguf",)
    # 该后端本身能提供的能力（与具体模型无关）
    capabilities: tuple[str, ...] = ("chat",)

    @property
    def default_variant(self) -> str:
        """默认变体（字典第一个键）。"""
        if not self.variants:
            raise BackendError(f"后端 {self.backend} 没有声明任何变体")
        return next(iter(self.variants))

    def variant(self, name: str | None = None) -> VariantSpec:
        """取变体规格；未指定时用默认变体。"""
        key = name or self.default_variant
        spec = self.variants.get(key)
        if spec is None:
            known = ", ".join(self.variants)
            raise BackendError(
                f"后端 {self.backend} 没有变体 {key!r}（可选：{known}）",
                code="runtime.variant_unavailable",
            )
        return spec


@runtime_checkable
class InferenceBackend(Protocol):
    """后端适配器协议：主进程侧只认这个。"""

    name: str

    @property
    def spec(self) -> BackendSpec: ...

    def supports(self, fmt: str) -> bool:
        """该后端能否加载这个格式的 artifact。"""
        ...


__all__ = [
    "CAPABILITIES",
    "FORMATS",
    "BackendError",
    "BackendSpec",
    "InferenceBackend",
    "VariantSpec",
]
