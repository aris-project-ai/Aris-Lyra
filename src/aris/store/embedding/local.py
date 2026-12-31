"""本地 embedding（主进程内推理）——**已退役**。

向量计算归 `inference` 模块的独立 worker（Python 3.13）：

- 主进程 Python 3.15 没有 `onnxruntime` / `openvino` 的 wheel；
- 模型可换 / 多后端之后，「本地 embedding」不再是一个 provider 而是一类后端；
- Bekko a25m 已从推荐清单移除，由 Granite R2 取代（`plan` §4.29）。

**本文件只为兼容旧的 import 路径保留**：任何调用都会抛 `EmbeddingError` 并指向
`inference`。不要往这里加功能；新代码一律 `call("inference.embed", texts)`。
"""

from __future__ import annotations

from pathlib import Path

from .base import EmbeddingError


class LocalBekkoProvider:
    """占位类：保留 import 路径，调用即失败。

    为什么还留着：`store/__init__.py` 的 `get_provider()` 回退路径与少量历史调用点
    仍会 import 它，直接删文件会让那些路径变成 `ImportError`（更难查）。
    """

    def __init__(self, model_id: str = "", *, data_dir: Path | None = None, **_: object) -> None:
        self._model_id = model_id

    @property
    def name(self) -> str:
        """提供方标识（保留形状，不表示可用）。"""
        return "local:retired"

    @property
    def dimension(self) -> int:
        """维度：本地 provider 已退役，这里报 0 让调用方走 inference。"""
        return 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        """不再提供推理。"""
        self._raise_retired()
        return []  # pragma: no cover —— 上一行必抛

    def warmup(self) -> None:
        """不再预热。"""
        self._raise_retired()

    def _raise_retired(self) -> None:
        raise EmbeddingError(
            "主进程内的本地 embedding 已退役：向量计算归 inference 模块的 worker。"
            "请用 `aris inference models add <模型>` 安装模型，"
            '代码里用 call("inference.embed", texts) 取向量。',
        )


def provider_from_config() -> LocalBekkoProvider:
    """历史入口：返回占位 provider（调用即报错）。"""
    return LocalBekkoProvider()


# 旧的 `DEFAULT_MODEL` 常量已随 Bekko 退役删除：模型身份现在归 `inference` 的 catalog。
__all__ = ["LocalBekkoProvider", "provider_from_config"]
