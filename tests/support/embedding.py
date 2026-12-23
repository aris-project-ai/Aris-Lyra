"""本地 embedding 可用性判定（S5b 之前恒为 False）。

主进程已不装 `onnxruntime` / `openvino` / `torch`（Python 3.15 没有对应 wheel），
本地推理迁到 `inference` 的独立 worker。需要真 embedding 的用例统一用它跳过，
而不是在每台机器上失败。
"""

from __future__ import annotations

import pytest


def embedding_available() -> bool:
    """主进程能否跑本地 embedding。"""
    try:
        from aris.store.embedding.local import LocalBekkoProvider

        LocalBekkoProvider().embed(["probe"])
        return True
    except Exception:  # noqa: BLE001 —— 任何失败都视为不可用
        return False


embedding_marks = [
    pytest.mark.embedding,
    pytest.mark.skipif(
        not embedding_available(),
        reason="本地 embedding 不可用（S5b 前主进程不装推理依赖；见 DEPENDENCIES.md）",
    ),
]


def requires_embedding(func):
    """同时打上 embedding 类别与「缺依赖就 skip」。"""
    for mark in embedding_marks:
        func = mark(func)
    return func


__all__ = ["embedding_available", "embedding_marks", "requires_embedding"]
