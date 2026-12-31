"""embedding 模型身份：`provider + model + revision + dimension`。

**放在 infra 而不是 inference**：`knowledge` / `memory` / `inference` 都要用它，
它是纯数据类型（不 import 任何模块），属于「跨模块共享的类型」——AGENTS §6 允许
纯类型引用走 `infra`，这样 `knowledge` 不必 import `inference`。

口径来自 `docs/forAiDoc/MEMORY.md` §12.1：**同维度不同模型也不可互换**——
向量空间由模型 / 版本 / 量化 / 训练数据共同决定，混用会静默变差。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ModelIdentity:
    """一个 embedding 模型的身份（库绑定 / 建表 / 校验共用）。"""

    provider: str
    model: str
    revision: str = ""
    dimension: int = 0

    def matches(self, other: ModelIdentity) -> bool:
        """两个身份是否一致（用于「库绑定 vs 当前模型」校验）。"""
        return (
            self.provider == other.provider
            and self.model == other.model
            and self.revision == other.revision
        )

    def to_dict(self) -> dict[str, Any]:
        """JSON 安全视图。"""
        return {
            "provider": self.provider,
            "model": self.model,
            "revision": self.revision,
            "dimension": self.dimension,
        }

    @property
    def label(self) -> str:
        """给人看的标识（`provider/model@revision`）。"""
        return f"{self.provider}/{self.model}" + (f"@{self.revision}" if self.revision else "")


# 库表里存身份用的四个列名（知识库与记忆共用同一套，`MEMORY.md` §11）
IDENTITY_COLUMNS: tuple[str, ...] = (
    "embedding_provider",
    "embedding_model",
    "embedding_revision",
    "embedding_dim",
)


__all__ = ["IDENTITY_COLUMNS", "ModelIdentity"]
