"""embedding 元信息：谁在算向量、怎么算（S5 §8 / `MEMORY.md` §12.1）。

**这是 artifact 的固有属性，不是用户配置**：维度、pooling、前缀、归一化决定了
「这个模型产出的向量是什么」，写错就是静默变差——向量照样能存能查，只是没有意义。

来源分两类（S5 §4「能力来源」）：

- **能探测的**：维度（ONNX 输出形状）、max_length（config.json）→ 加载/下载时自动读；
- **推不出来的**：pooling、query / document 前缀、是否归一化 → **必须由 artifact 声明**，
  推荐清单给推荐模型预填；用户加自定义模型时要求填，不猜。

不写进 `<data>/config/`：它不是可调参数，是模型的身份的一部分（`MEMORY.md` §12.1
「同维度不同模型也不可互换」）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# 身份类型归 infra（跨模块共享的纯数据），这里只 re-export 供本模块使用
from ..infra.embedding_identity import IDENTITY_COLUMNS, ModelIdentity

# pooling 只有两种实现（v1）：CLS 取首 token，mean 按 attention mask 加权平均
POOLING_CLS = "cls"
POOLING_MEAN = "mean"
POOLING_CHOICES: tuple[str, ...] = (POOLING_CLS, POOLING_MEAN)

# artifact 目录下的元信息文件名（与 manifest.json 分开：manifest 在模型层，这个在 artifact 层）
META_FILE = "embedding.json"


class EmbeddingMetaError(ValueError):
    """元信息缺失或非法：`code` 落在 `model.*` 命名空间。"""

    code = "model.invalid_artifact"


@dataclass(frozen=True, slots=True)
class EmbeddingMeta:
    """一个 embedding artifact 的推理参数。"""

    dimension: int
    pooling: str = POOLING_CLS
    normalize: bool = True
    query_prefix: str = ""
    document_prefix: str = ""
    # **推理上限**，不是模型的原生上下文：32K 是训练上限，但 CPU 上注意力是 O(n²)，
    # 实测 4000 token 就要 2.7 GB、8000 token 爆掉。默认按「够用且安全」取 2048。
    max_length: int = 512
    # 模型支持的原生上下文（只作展示与「能不能再调高」的依据，不直接用于推理）
    native_context: int = 0
    # **相似度地板**：语义无关的文本之间的余弦相似度（各向异性导致，不等于 0）。
    # 本机实测 Granite 97M：无关语句中位数 0.684 / 95 分位 0.731，同义 0.91~0.94。
    # 调用方判「相关」必须用**相对阈值**（高于地板多少），用绝对阈值会把一切判成相关。
    similarity_floor: float = 0.0
    # Matryoshka 截断维度（0 = 不截断）：模型原生维度 → 这个维度，截断在归一化之前。
    # 质量档 311M 用它在 768 原生上取 384，与 97M 同宽（省存储、可直接对比）。
    truncate_dim: int = 0
    # 加载后探测到的实际值（与声明不一致时以实际为准并记日志，S5 §4「加载后探测校正」）
    probed_dimension: int = 0

    def __post_init__(self) -> None:
        """校验：维度必须为正，pooling 必须是已知实现。"""
        if self.dimension <= 0:
            raise EmbeddingMetaError(f"维度必须为正整数，得到 {self.dimension}")
        if self.pooling not in POOLING_CHOICES:
            raise EmbeddingMetaError(
                f"未知 pooling {self.pooling!r}（可选：{', '.join(POOLING_CHOICES)}）"
            )
        if self.max_length <= 0:
            raise EmbeddingMetaError(f"max_length 必须为正整数，得到 {self.max_length}")

    @property
    def effective_dimension(self) -> int:
        """实际维度：探测值优先（模型说了算），其次声明值。"""
        return self.probed_dimension or self.dimension

    def to_dict(self) -> dict[str, Any]:
        """JSON 安全视图（写进 embedding.json）。"""
        data: dict[str, Any] = {
            "dimension": self.dimension,
            "pooling": self.pooling,
            "normalize": self.normalize,
            "max_length": self.max_length,
        }
        if self.native_context:
            data["native_context"] = self.native_context
        if self.similarity_floor:
            data["similarity_floor"] = round(self.similarity_floor, 4)
        if self.truncate_dim:
            data["truncate_dim"] = self.truncate_dim
        # 前缀为空时不写键：让文件里只出现「真的有前缀」的模型
        if self.query_prefix:
            data["query_prefix"] = self.query_prefix
        if self.document_prefix:
            data["document_prefix"] = self.document_prefix
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EmbeddingMeta:
        """从 embedding.json / 推荐清单还原。"""
        try:
            dimension = int(data.get("dimension", 0))
        except (TypeError, ValueError) as exc:
            raise EmbeddingMetaError(f"dimension 不是整数：{data.get('dimension')!r}") from exc
        return cls(
            dimension=dimension,
            pooling=str(data.get("pooling", POOLING_CLS)),
            normalize=bool(data.get("normalize", True)),
            query_prefix=str(data.get("query_prefix", "") or ""),
            document_prefix=str(data.get("document_prefix", "") or ""),
            max_length=int(data.get("max_length", 512) or 512),
            native_context=int(data.get("native_context", 0) or 0),
            similarity_floor=float(data.get("similarity_floor", 0.0) or 0.0),
            truncate_dim=int(data.get("truncate_dim", 0) or 0),
        )


def meta_path(artifact_dir: Path) -> Path:
    """artifact 目录下的元信息文件路径。"""
    return artifact_dir / META_FILE


def read_meta(artifact_dir: Path) -> EmbeddingMeta | None:
    """读 `embedding.json`；缺失返回 None，损坏抛 :class:`EmbeddingMetaError`。"""
    path = meta_path(artifact_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EmbeddingMetaError(f"{path} 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise EmbeddingMetaError(f"{path} 必须是 JSON 对象")
    return EmbeddingMeta.from_dict(data)


def write_meta(artifact_dir: Path, meta: EmbeddingMeta) -> Path:
    """写 `embedding.json`（原子写；目录不存在就建）。"""
    artifact_dir.mkdir(parents=True, exist_ok=True)
    path = meta_path(artifact_dir)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


__all__ = [
    "IDENTITY_COLUMNS",
    "META_FILE",
    "POOLING_CHOICES",
    "POOLING_CLS",
    "POOLING_MEAN",
    "EmbeddingMeta",
    "EmbeddingMetaError",
    "ModelIdentity",
    "meta_path",
    "read_meta",
    "write_meta",
]
