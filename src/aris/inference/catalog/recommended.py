"""内置推荐清单（S5 §8「embedding」/ §4「模型目录」）。

**只是「推荐」，不是白名单**：用户可添加任意模型（S5 §4「模型不锁死」）。

推荐项在这里写全**推理元信息**（维度 / pooling / 前缀 / 归一化 / max_length）：
这些是 artifact 的固有属性，`embedding.json` 推不出来（pooling 和前缀在文件里没有），
所以推荐清单必须预填，下载后写进 artifact 目录（见 `inference/embedding_meta.py`）。
用户加**自定义**模型时没有清单可依，必须自己填——不猜默认值，猜错是静默变差。

Granite R2 是**推荐默认**，不是写死在代码里的唯一模型：`inference.toml` 的
`default_embedding_model` 留空时才落到这里的第一项。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..embedding_meta import POOLING_CLS, EmbeddingMeta


@dataclass(frozen=True, slots=True)
class Recommended:
    """一条推荐项（含 artifact 的完整推理元信息）。"""

    model_id: str
    display_name: str
    repo: str
    license: str
    kind: str  # chat / embedding / decision
    verified: bool
    notes: str = ""
    # 推荐 artifact：格式 / 量化 / 文件名 / 最少显存（MB）
    format: str = "onnx"
    quantization: str = ""
    files: tuple[str, ...] = ()
    min_vram_mb: int = 0
    # 下载后要跑的后端（由格式决定，这里只写推荐的那个）
    backend: str = "onnx_runtime"
    # 推理元信息：**只对 embedding 类有意义**；写全了下载后直接落 embedding.json
    meta: EmbeddingMeta | None = None
    # 上游 sha256（文件名 → 校验值）：来自下载源 API，**校验值不能来自镜像**。
    # 空表 = 该模型不做校验（只在拿不到上游值时出现，正常推荐项都应填满）。
    sha256: dict[str, str] = field(default_factory=dict)

    @property
    def dimension(self) -> int:
        """向量维度（embedding 类才有，非 embedding 返回 0）。"""
        return self.meta.effective_dimension if self.meta is not None else 0

    def embedding_meta(self) -> EmbeddingMeta:
        """取推理元信息；非 embedding 推荐项调用即报错（调用方不该这么问）。"""
        if self.meta is None:
            raise ValueError(f"{self.model_id} 不是 embedding 模型，没有 embedding 元信息")
        return self.meta


# 质量档：Granite 311M 原生 768 维，用 Matryoshka 截到 384（比 97M 高约 4.7 分，约 3 倍算力）
GRANITE_311M = Recommended(
    model_id="granite-embedding-311m-multilingual-r2",
    display_name="Granite Embedding 311M Multilingual R2（质量档）",
    repo="ibm-granite/granite-embedding-311m-multilingual-r2",
    license="Apache-2.0",
    kind="embedding",
    verified=False,
    notes="Matryoshka 截到 384 维；质量更高，算力约 3 倍。未在本机实测。",
    format="onnx",
    quantization="fp32",
    files=("onnx/model.onnx", "tokenizer.json", "tokenizer_config.json", "config.json"),
    min_vram_mb=0,
    # 768 原生；截断到 384 由 ONNX 输出形状决定（见 artifact 的 embedding.json）
    meta=EmbeddingMeta(
        dimension=384,
        pooling=POOLING_CLS,
        normalize=True,
        max_length=2048,
        native_context=32768,
        # 本机实测：无关语句两两余弦中位 0.684 / 95 分位 0.731（各向异性，不是 0）
        similarity_floor=0.73,
        # 质量档：768 原生 → Matryoshka 截到 384，与 97M 同宽
        truncate_dim=384,
    ),
    sha256={
        "onnx/model.onnx": "75f9f258bf5013f5fe8a4dad61dd0fd16ac0cbaa7a106e3d3f41c2d04a42d541",
        "tokenizer.json": "0087c868b33bad550a78a08d19798cfd7f713cde4f020803b8f51f405503e15f",
        "tokenizer_config.json": "7947bdf0378520e69ca412b8c4dacd1cffa8aef099f851fdd5c65aa27c6b36a0",
        "config.json": "e1e3fc842a8e0537e25d6e4c93879698b92ae96722e8c162bef334b57978a3b0",
    },
)

# 推荐默认：97M / 384 维 / 32K / Apache-2.0，官方带 ONNX 产物
GRANITE_97M = Recommended(
    model_id="granite-embedding-97m-multilingual-r2",
    display_name="Granite Embedding 97M Multilingual R2",
    repo="ibm-granite/granite-embedding-97m-multilingual-r2",
    license="Apache-2.0",
    kind="embedding",
    verified=False,
    notes="推荐默认：97M / 384 维 / 32K 上下文；ModernBERT + CLS pooling，无 query 前缀。",
    format="onnx",
    quantization="fp32",
    files=("onnx/model.onnx", "tokenizer.json", "tokenizer_config.json", "config.json"),
    min_vram_mb=0,
    meta=EmbeddingMeta(
        dimension=384,
        pooling=POOLING_CLS,
        normalize=True,
        max_length=2048,
        native_context=32768,
        # 本机实测：无关语句两两余弦中位 0.684 / 95 分位 0.731（各向异性，不是 0）
        similarity_floor=0.73,
    ),
    # 上游 sha256（2026-12-02 取自 ModelScope 文件 API）
    sha256={
        "onnx/model.onnx": "68e592b160673d30250824c1116bc6ab33f70efb22b97c9e1d7ce1e69c1c9d70",
        "tokenizer.json": "4f2842d568e2724370aec203652a42ac783c7937f8347a1a2cc7506d71f1582f",
        "tokenizer_config.json": "6ed69389e30a8ecabfce2f9ebcdf0c908b34056f24d994340f2f216521c057d5",
        "config.json": "de948b0bdc6f356afad7a84b276d8dd7e7fe10fb9add1bb5e610621c28e41ebc",
    },
)

# 只做 embedding 推荐：chat / 双工 / 决策都不预置（S5 §4「模型不锁死」/ §4.12）
RECOMMENDED: tuple[Recommended, ...] = (GRANITE_97M, GRANITE_311M)


def recommended_for(kind: str) -> list[Recommended]:
    """按类型取推荐项（chat / decision 在 v1.0 是空列表，页面据此置灰）。"""
    return [item for item in RECOMMENDED if item.kind == kind]


def find(model_id: str) -> Recommended | None:
    """按 model id 找推荐项。"""
    for item in RECOMMENDED:
        if item.model_id == model_id:
            return item
    return None


def default_embedding() -> Recommended:
    """默认 embedding 推荐项（`inference.toml` 未指定时用它）。"""
    return GRANITE_97M


__all__ = [
    "GRANITE_97M",
    "GRANITE_311M",
    "RECOMMENDED",
    "Recommended",
    "default_embedding",
    "find",
    "recommended_for",
]
