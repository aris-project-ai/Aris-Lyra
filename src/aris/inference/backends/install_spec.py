"""后端 → 安装规格的映射（S5 §3 / S5b §12）。

**依赖不锁精确版本**（`docs/forAiDoc/DEPENDENCIES.md`）：只约束主版本范围，装最新兼容版，
实际版本由 `runtime.json` 记录。

每个后端可以有多个**变体**（按硬件区分的产物）。选变体 = 选包名 / 选 wheel 索引，
在**安装期**决定；运行期只从「实际可用的 EP」里挑。

## ONNX Runtime 的四个变体（2026-12-01 实测）

| 变体 | 包 | 内含 EP | Linux cp313 wheel |
|---|---|---|---|
| `cpu` | `onnxruntime` | CPU | ✅ |
| `cuda` | `onnxruntime-gpu` | CUDA + CPU | ✅ |
| `openvino` | `onnxruntime-openvino` | OpenVINO + CPU | ✅（版本落后一个 minor：1.24.1） |
| `directml` | `onnxruntime-directml` | DirectML + CPU | ❌ **只有 Windows** |

> **DerectML 在 Linux 上不存在**：`onnxruntime-directml` 只有 win_amd64 / win_arm64 wheel，
> Linux 上装不到。所以 `MEMORY.md` §12.2 里的 `onnx-directml` 只能作为 Windows 预留项，
> v1 不承诺（v1 本地推理只保证 Linux x86_64，见 `plan` §4.29「硬件与验证」）。

## llama.cpp 的变体

llama.cpp 的 GPU wheel 是 `py3-none`（不绑 Python 版本），靠**不同索引**区分 CUDA / ROCm / Vulkan。
"""

from __future__ import annotations

from .base import BackendSpec, VariantSpec

# llama-cpp-python 的**全部**变体都必须走官方 wheel 索引（含 cpu）：
# PyPI 上只有 sdist（实测 2026-12-01：`total files: 1`），从源码装要完整 CMake 工具链，
# 本机 CMake 是坏的（`Could not find CMAKE_ROOT !!! /bedrock/cross/pin/share/cmake`）——
# 这不是我们能替用户修的东西。官方索引里有 `py3-none-manylinux2014_x86_64` 预编译包。
LLAMA_CPP_INDEX = {
    "cpu": "https://abetlen.github.io/llama-cpp-python/whl/cpu",
    "cu124": "https://abetlen.github.io/llama-cpp-python/whl/cu124",
    "rocm72": "https://abetlen.github.io/llama-cpp-python/whl/rocm6.2",
    "vulkan": "https://abetlen.github.io/llama-cpp-python/whl/vulkan",
}

# 协议层依赖：worker 的所有控制帧都走 msgpack。它不属于任何后端，
# 但**必须装在 worker venv 里**（worker 不 import 主进程的 aris 包），所以每个变体都带。
PROTOCOL_PACKAGES: tuple[str, ...] = ("msgpack>=1.1,<2",)

_LLAMA_BASE = ("llama-cpp-python>=0.3,<0.4",)
# llama-cpp-python 的预编译 wheel 托管在 GitHub Releases：必须我们自己按镜像取回，
# 不能指望 uv 顺着索引直连（索引里的 href 是绝对 github 地址）。
_LLAMA_GH: tuple[tuple[str, str], ...] = (("llama-cpp-python", ">=0.3,<0.4"),)
_ONNX_BASE = ("numpy>=1.26,<3", "tokenizers>=0.21,<1", *PROTOCOL_PACKAGES)

# 后端清单：**第一个变体是默认变体**
BACKENDS: dict[str, BackendSpec] = {
    "onnx_runtime": BackendSpec(
        backend="onnx_runtime",
        formats=("onnx",),
        capabilities=("embedding",),
        variants={
            "cpu": VariantSpec(
                packages=("onnxruntime>=1.20,<2", *_ONNX_BASE),
                imports=("onnxruntime", "tokenizers", "numpy", "msgpack"),
                device="cpu",
                estimated_mb=200,
            ),
            "cuda": VariantSpec(
                packages=("onnxruntime-gpu>=1.20,<2", *_ONNX_BASE),
                imports=("onnxruntime", "tokenizers", "numpy", "msgpack"),
                device="cuda",
                estimated_mb=1000,
            ),
            "openvino": VariantSpec(
                packages=("onnxruntime-openvino>=1.20,<2", *_ONNX_BASE),
                imports=("onnxruntime", "tokenizers", "numpy", "msgpack"),
                device="openvino",
                estimated_mb=400,
            ),
            # Windows 专用；Linux 上装不到（没有 wheel），闸门会拦住
            "directml": VariantSpec(
                packages=("onnxruntime-directml>=1.20,<2", *_ONNX_BASE),
                imports=("onnxruntime", "tokenizers", "numpy", "msgpack"),
                device="directml",
                estimated_mb=300,
            ),
        },
    ),
    # 决策模型：**只能走 xllamacpp**——llama-cpp-python 0.3.38 没有 systemone 入口（T10 实测）
    "xllamacpp": BackendSpec(
        backend="xllamacpp",
        formats=("gguf",),
        capabilities=("decision",),
        variants={
            "cpu": VariantSpec(
                packages=("xllamacpp>=0.2,<0.3", *PROTOCOL_PACKAGES),
                imports=("xllamacpp", "msgpack"),
                device="cpu",
                estimated_mb=400,
            ),
        },
    ),
    "llama_cpp": BackendSpec(
        backend="llama_cpp",
        formats=("gguf", "safetensors"),
        capabilities=("chat",),
        variants={
            "cpu": VariantSpec(
                packages=(*_LLAMA_BASE, *PROTOCOL_PACKAGES),
                imports=("llama_cpp", "msgpack"),
                index_url=LLAMA_CPP_INDEX["cpu"],
                github_wheel=_LLAMA_GH,
                device="cpu",
                estimated_mb=200,
            ),
            "cu124": VariantSpec(
                packages=(*_LLAMA_BASE, *PROTOCOL_PACKAGES),
                imports=("llama_cpp", "msgpack"),
                index_url=LLAMA_CPP_INDEX["cu124"],
                github_wheel=_LLAMA_GH,
                device="cuda",
                estimated_mb=1000,
            ),
            "rocm72": VariantSpec(
                packages=(*_LLAMA_BASE, *PROTOCOL_PACKAGES),
                imports=("llama_cpp", "msgpack"),
                index_url=LLAMA_CPP_INDEX["rocm72"],
                github_wheel=_LLAMA_GH,
                device="rocm",
                estimated_mb=1200,
            ),
            "vulkan": VariantSpec(
                packages=(*_LLAMA_BASE, *PROTOCOL_PACKAGES),
                imports=("llama_cpp", "msgpack"),
                index_url=LLAMA_CPP_INDEX["vulkan"],
                github_wheel=_LLAMA_GH,
                device="vulkan",
                estimated_mb=300,
            ),
        },
    ),
}


def spec_for(backend: str) -> BackendSpec:
    """按后端名取规格；未知后端报可读错误并列出可选。"""
    key = backend.strip().lower()
    spec_ = BACKENDS.get(key)
    if spec_ is None:
        known = ", ".join(sorted(BACKENDS))
        raise ValueError(f"未知推理后端 {backend!r}（v1 支持：{known}）")
    return spec_


def known_backends() -> tuple[str, ...]:
    """v1 支持的后端名。"""
    return tuple(sorted(BACKENDS))


def known_variants(backend: str) -> tuple[str, ...]:
    """某后端声明了哪些变体。"""
    return tuple(spec_for(backend).variants)


def variant_spec(backend: str, variant: str | None = None) -> VariantSpec:
    """取某后端某变体的安装规格。"""
    return spec_for(backend).variant(variant)


__all__ = [
    "BACKENDS",
    "LLAMA_CPP_INDEX",
    "PROTOCOL_PACKAGES",
    "known_backends",
    "known_variants",
    "spec_for",
    "variant_spec",
]
