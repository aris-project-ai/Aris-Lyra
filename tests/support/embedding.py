"""需要真 embedding 的用例：什么时候跳过。

向量计算在 `inference` 的独立 worker 里，要装两样东西才跑得起来：推理运行时与一个
embedding 模型。这里只区分「没装」和「装了却坏」：

- **没装**（模块关闭 / 没装运行时 / 没下载模型）→ 跳过，原因里写该装什么；
- **装了却坏** → 不跳过，让用例自己失败。

**不做「试着算一条向量、失败就跳过」的探测**：那样「坏了」也会被当成「没装」，整批用例
静默消失而没人发现。真算一条向量要起 worker、加载模型（冷启动十几秒），也只该发生在
真正需要的地方——CI 集成档的 `ARIS_REQUIRE_EMBEDDING=1`（`marks.require_services`）。
"""

from __future__ import annotations

import pytest


def embedding_skip_reason() -> str | None:
    """带 `embedding` 标记的用例为什么该跳过；装齐了返回 None。

    只查模块开关、文件系统和模型清单，**不加载模型**。后端 / 变体的选择与
    `inference.embed.EmbeddingService._load_locked` 保持一致。
    """
    from aris.infra.modules import module_enabled

    if not module_enabled("inference"):
        return "inference 模块已关闭（data/config/modules.toml）"

    from aris.inference.embed import EmbeddingError, service
    from aris.inference.runtime.layout import current_version, path_for

    version = current_version("onnx_runtime", "cpu") or "default"
    runtime = path_for("onnx_runtime", "cpu", version)
    if not runtime.python.is_file():
        return "未安装推理运行时（aris inference runtime install onnx_runtime --variant cpu）"
    try:
        service()._pick_model()
    except EmbeddingError as exc:
        if exc.code == "model.not_found":
            return str(exc)
        raise
    return None


def embedding_probe_error() -> str | None:
    """真算一条向量：能算返回 None，否则返回错误原文（会加载模型，只给集成档用）。"""
    try:
        from aris.inference.embed import service

        service().embed(["probe"])
    except Exception as exc:  # noqa: BLE001 —— 这里只负责把失败原文带回去
        return f"{type(exc).__name__}: {exc}"
    return None


def requires_embedding(func):
    """打上 embedding 类别标记；跳过逻辑在 `conftest.py` 的 `_skip_unprovisioned_embedding`。"""
    return pytest.mark.embedding(func)


__all__ = ["embedding_probe_error", "embedding_skip_reason", "requires_embedding"]
