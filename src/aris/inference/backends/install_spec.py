"""后端 → 安装规格（`BackendSpec`）的映射。

**依赖不锁精确版本**（`docs/forAiDoc/DEPENDENCIES.md`）：只约束主版本范围，装最新兼容版，
实际版本由 `runtime.json` 记录。

这里只放「装什么」，不放「怎么加载」——加载在 `<backend>/worker_side.py`（worker 侧）。
"""

from __future__ import annotations

from ..runtime.install import BackendSpec

# llama-cpp-python 的 GPU wheel 索引（CPU 变体走 PyPI 默认索引）
LLAMA_CPP_INDEX = {
    "cu124": "https://abetlen.github.io/llama-cpp-python/whl/cu124",
    "rocm72": "https://abetlen.github.io/llama-cpp-python/whl/rocm6.2",
    "vulkan": "https://abetlen.github.io/llama-cpp-python/whl/vulkan",
}

_SPECS: dict[str, BackendSpec] = {
    "llama_cpp": BackendSpec(
        backend="llama_cpp",
        packages=("llama-cpp-python>=0.3,<0.4", "msgpack>=1.1,<2"),
        extra_index=dict(LLAMA_CPP_INDEX),
    ),
    "onnx_runtime": BackendSpec(
        backend="onnx_runtime",
        # msgpack 是**协议层依赖**：worker 的所有控制帧都走它，不是后端自己的需要。
        # 但它必须装在 worker venv 里（worker 不 import 主进程的 aris 包），
        # 所以每个后端都得带上——漏了会在握手前就 ModuleNotFoundError。
        packages=(
            "onnxruntime>=1.20,<2",
            "tokenizers>=0.21,<1",
            "numpy>=1.26,<3",
            "msgpack>=1.1,<2",
        ),
        extra_index={},
    ),
}

# 装完要能 import 的顶层模块（自检用；与上面的包名不一定同名）
IMPORTS: dict[str, tuple[str, ...]] = {
    "llama_cpp": ("llama_cpp", "msgpack"),
    "onnx_runtime": ("onnxruntime", "tokenizers", "numpy", "msgpack"),
}


def spec_for(backend: str) -> BackendSpec:
    """按后端名取安装规格；未知后端报可读错误并列出可选。"""
    key = backend.strip().lower()
    spec = _SPECS.get(key)
    if spec is None:
        known = ", ".join(sorted(_SPECS))
        raise ValueError(f"未知推理后端 {backend!r}（v1 支持：{known}）")
    return spec


def imports_for(backend: str) -> tuple[str, ...]:
    """装完要能 import 的模块名（自检用）。"""
    return IMPORTS.get(backend.strip().lower(), ())


def known_backends() -> tuple[str, ...]:
    """v1 支持的后端名。"""
    return tuple(sorted(_SPECS))


__all__ = ["IMPORTS", "imports_for", "known_backends", "spec_for"]
