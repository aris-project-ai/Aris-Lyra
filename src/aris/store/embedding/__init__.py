"""embedding 协议（`store` 侧只剩类型与错误，实现归 `inference`）。

- 协议：`base.EmbeddingProvider`（文本 → 向量，维度由提供方决定）；
- 错误：`base.EmbeddingError`（`store.embed` 门面在 inference 不可用时抛它）；
- **本地实现已退役**：向量计算归 `inference` 的 worker（`plan` §4.29 / S5b）。

调用方一律经总线：`call("store.embed", texts)`（门面）或 `call("inference.embed", texts)`。
`store` 不再自己加载模型——主进程 3.15 装不了 onnxruntime / openvino。
"""

from __future__ import annotations

from .base import EmbeddingError, EmbeddingProvider


def get_provider() -> EmbeddingProvider:
    """历史入口：本地 provider 已退役，直接给出可操作的错误。

    保留这个函数是为了让旧调用点拿到**可读错误**而不是 `ImportError`。
    """
    raise EmbeddingError(
        "本地 embedding provider 已退役（S5b）：向量计算归 inference 模块，"
        '请用 call("inference.embed", texts)；模型用 `aris inference models add` 安装。',
    )


def embed(texts: list[str]) -> list[list[float]]:
    """历史入口：同 `get_provider()`，调用即报错。"""
    get_provider()
    return []  # pragma: no cover


__all__ = ["EmbeddingError", "EmbeddingProvider", "embed", "get_provider"]
