"""ONNX Runtime embedding 后端（S5 §8「embedding」/ T6）。

跑在 **worker venv** 里（Python 3.13 + onnxruntime + tokenizers）：主进程 3.15 没有
`onnxruntime` / `openvino` 的 wheel。本文件**不 import aris**、不 import loguru。

设计要点（S5 §8）：

- **维度不定死 384**：从 ONNX 输出形状读，artifact 声明什么就是什么；
- **query / document 前缀与 pooling 由 artifact 声明**，不按模型名硬编码；
- Granite R2 是 ModernBERT + **CLS pooling**，不是 mean pooling；
- 批大小 / 线程从 params 来，缺省取核数一半、上限 8。
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any


class EmbeddingError(RuntimeError):
    """worker 侧 embedding 失败：`code` 落在 `model.*` / `device.*`。"""

    code = "model.error"

    def __init__(self, message: str, *, code: str | None = None, retryable: bool = False) -> None:
        if code is not None:
            self.code = code
        self.retryable = retryable
        super().__init__(message)


# pooling 策略：由 artifact 声明，不猜
POOLING_CLS = "cls"
POOLING_MEAN = "mean"

# 设备名 → ONNX Runtime 的 EP 名。auto 交给 `_select_providers` 按可用列表挑。
EP_NAMES: dict[str, str] = {
    "cpu": "CPUExecutionProvider",
    "cuda": "CUDAExecutionProvider",
    "openvino": "OpenVINOExecutionProvider",
    "directml": "DmlExecutionProvider",
}


def create() -> OnnxEmbedding:
    """工厂函数（worker 按名字调用）。"""
    return OnnxEmbedding()


class OnnxEmbedding:
    """ONNX Runtime 文本编码器。"""

    def __init__(self) -> None:
        self._session: Any = None
        self._tokenizer: Any = None
        self._dimension = 0
        self._pooling = POOLING_CLS
        self._query_prefix = ""
        self._document_prefix = ""
        self._max_length = 512
        self._batch_size = 16
        self._threads = 0
        self._native_context = 0
        self._ep = "auto"
        self._active_ep = ""
        self._truncate_dim = 0
        self._normalize = True
        self._padding_ok = True

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def load(self, model_dir: str, **params: Any) -> None:
        """加载 ONNX 模型 + tokenizer（artifact 目录）。"""
        root = Path(model_dir)
        if not root.is_dir():
            raise EmbeddingError(f"artifact 目录不存在：{root}", code="model.not_found")
        self._apply_params(root, params)

        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise EmbeddingError(
                f"worker 里没有 onnxruntime：{exc}", code="runtime.broken"
            ) from exc

        model_path = self._find_model_file(root)
        options = ort.SessionOptions()
        if self._threads:
            options.intra_op_num_threads = self._threads
            options.inter_op_num_threads = 1
        providers = self._select_providers(ort)
        try:
            self._session = ort.InferenceSession(
                str(model_path), sess_options=options, providers=providers
            )
        except Exception as exc:
            # onnxruntime 的异常类型不稳定，统一转成可读错误
            raise EmbeddingError(f"加载 ONNX 失败：{exc}", code="model.load_failed") from exc

        # 实际生效的 EP（写进 capabilities 供页面显示）；取不到就留空，不影响推理
        with contextlib.suppress(Exception):
            providers = self._session.get_providers()
            self._active_ep = providers[0] if providers else ""
        self._tokenizer = self._load_tokenizer(root)
        self._dimension = self._probe_dimension()

    def _select_providers(self, ort: Any) -> list[str]:
        """从**实际可用**的 EP 里挑（`get_available_providers()` 说了算）。

        为什么不能按声明的 EP 硬来：`get_all_providers()` 认得 19 个 EP 名，
        但包里没编进去的 EP 调用时直接报错。实测标准 `onnxruntime` 只有 CPU EP，
        CUDA EP 要 `onnxruntime-gpu`、OpenVINO EP 要 `onnxruntime-openvino`。
        """
        available = list(ort.get_available_providers())
        wanted = self._ep
        if wanted and wanted != "auto":
            target = EP_NAMES.get(wanted, "")
            if target and target in available:
                return [target] + [p for p in available if p != target]
            raise EmbeddingError(
                f"变体里没有 {wanted} EP（可用：{', '.join(available)}）；"
                "装对应变体后再用（如 onnx_runtime/cuda）",
                code="device.not_available",
            )
        # auto：按「加速优先、CPU 兜底」的顺序取第一个可用的
        for name in ("CUDAExecutionProvider", "OpenVINOExecutionProvider"):
            if name in available:
                return [name, "CPUExecutionProvider"]
        return ["CPUExecutionProvider"]

    def _apply_params(self, root: Path, params: dict[str, Any]) -> None:
        """参数优先级：调用参数 > artifact 的 embedding.json > 默认值。"""
        meta = self._read_meta(root)
        merged = {**meta, **{k: v for k, v in params.items() if v is not None}}
        self._pooling = str(merged.get("pooling", POOLING_CLS)).lower()
        if self._pooling not in (POOLING_CLS, POOLING_MEAN):
            raise EmbeddingError(f"未知 pooling：{self._pooling}", code="model.invalid_artifact")
        self._query_prefix = str(merged.get("query_prefix", "") or "")
        self._document_prefix = str(merged.get("document_prefix", "") or "")
        self._normalize = bool(merged.get("normalize", True))
        # Matryoshka 截断（S5 §8「质量档」）：311M 原生 768，截到 384 省存储与检索开销。
        # **截断在归一化之前**做：先截再归一才对得上「维度 384 的向量」这个定义。
        self._truncate_dim = int(merged.get("truncate_dim", 0) or 0)
        # **推理上限**：不用 native_context（32K）——CPU 上注意力是 O(n²)，
        # 实测 4000 token 要 2.7 GB、8000 token 直接爆内存。
        self._max_length = int(merged.get("max_length", 512) or 512)
        # 模型原生上下文：只记进 capabilities 供展示，不用于截断
        self._native_context = int(merged.get("native_context", 0) or 0)
        self._batch_size = int(merged.get("batch_size", 16) or 16)
        threads = int(merged.get("threads", 0) or 0)
        if threads <= 0:
            cores = os.cpu_count() or 1
            threads = min(max(cores // 2, 1), 8)
        self._threads = threads
        self._ep = str(merged.get("device", "auto") or "auto")

    def _read_meta(self, root: Path) -> dict[str, Any]:
        """读 artifact 自带的 `embedding.json`（不存在则空）。"""
        path = root / "embedding.json"
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EmbeddingError(
                f"embedding.json 解析失败：{exc}", code="model.invalid_artifact"
            ) from exc
        return data if isinstance(data, dict) else {}

    def _find_model_file(self, root: Path) -> Path:
        """找 ONNX 文件：优先 `onnx/model.onnx`，其次根目录第一个 .onnx。"""
        preferred = root / "onnx" / "model.onnx"
        if preferred.is_file():
            return preferred
        candidates = sorted(root.rglob("*.onnx"))
        if not candidates:
            raise EmbeddingError(f"{root} 下没有 .onnx 文件", code="model.not_found")
        return candidates[0]

    def _load_tokenizer(self, root: Path) -> Any:
        """加载 tokenizer.json（tokenizers 库，不引 transformers）。"""
        try:
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise EmbeddingError(f"worker 里没有 tokenizers：{exc}", code="runtime.broken") from exc
        path = root / "tokenizer.json"
        if not path.is_file():
            raise EmbeddingError(f"缺少 tokenizer.json：{root}", code="model.not_found")
        try:
            tokenizer = Tokenizer.from_file(str(path))
        except Exception as exc:
            raise EmbeddingError(f"加载 tokenizer 失败：{exc}", code="model.load_failed") from exc
        tokenizer.enable_truncation(max_length=self._max_length)
        try:
            tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        except Exception:  # noqa: BLE001 —— 有的 tokenizer 没有 [PAD]，不阻塞
            self._padding_ok = False
        return tokenizer

    def _probe_dimension(self) -> int:
        """从 ONNX 输出形状读维度（**不写死 384**）；声明了截断就用截断后的维度。"""
        try:
            outputs = self._session.get_outputs()
        except Exception as exc:
            raise EmbeddingError(f"读取输出形状失败：{exc}", code="model.load_failed") from exc
        for output in outputs:
            shape = list(getattr(output, "shape", []) or [])
            if len(shape) >= 2 and isinstance(shape[-1], int) and shape[-1] > 0:
                native = int(shape[-1])
                if self._truncate_dim and self._truncate_dim < native:
                    logger_note = f"Matryoshka 截断 {native} → {self._truncate_dim}"
                    print(f"[worker] {logger_note}", file=sys.stderr)
                    return self._truncate_dim
                return native
        raise EmbeddingError("无法从 ONNX 输出形状推断维度", code="model.invalid_artifact")

    def unload(self) -> None:
        """释放模型（幂等）。"""
        self._session = None
        self._tokenizer = None
        self._dimension = 0

    # ------------------------------------------------------------------
    # 能力与推理
    # ------------------------------------------------------------------

    @property
    def dimension(self) -> int:
        """向量维度（从模型读，不定死）。"""
        return self._dimension

    def capabilities(self) -> dict[str, Any]:
        """能力表（embedding 后端只声明 embedding）。"""
        return {
            "chat": False,
            "embedding": True,
            "decision": False,
            "tools": False,
            "stream": False,
            "dimension": self._dimension,
            "pooling": self._pooling,
            "max_length": self._max_length,
            "native_context": self._native_context,
            "device": self._active_ep or "CPUExecutionProvider",
        }

    def embed(self, texts: list[str]) -> list[list[float]]:
        """批量编码；空输入直接返回空列表（不加载、不算）。"""
        if not texts:
            return []
        if self._session is None or self._tokenizer is None:
            raise EmbeddingError("模型未加载：先发 load", code="model.not_loaded")
        if self._query_prefix or self._document_prefix:
            # 调用方传的是「要检索的文本」，按 document 口径处理；query 前缀由主进程在
            # 检索路径上显式传入（见 T6 的 store 侧接线）。
            texts = [f"{self._document_prefix}{text}" for text in texts]
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            vectors.extend(self._encode_batch(batch))
        return vectors

    def _encode_batch(self, batch: list[str]) -> list[list[float]]:
        """一个 batch 的前向 + pooling + 归一化。"""
        import numpy as np

        encodings = self._tokenizer.encode_batch(batch)
        max_len = max(len(enc.ids) for enc in encodings)
        input_ids = np.zeros((len(batch), max_len), dtype=np.int64)
        attention = np.zeros((len(batch), max_len), dtype=np.int64)
        for row, enc in enumerate(encodings):
            length = len(enc.ids)
            input_ids[row, :length] = enc.ids
            attention[row, :length] = enc.attention_mask
        feeds = {"input_ids": input_ids, "attention_mask": attention}
        try:
            outputs = self._session.run(None, feeds)
        except Exception as exc:
            # 有的模型还要 token_type_ids：补一版零向量重试一次
            if "Invalid input name" not in str(exc) and "token_type_ids" not in str(exc):
                raise EmbeddingError(f"ONNX 推理失败：{exc}", code="device.oom") from exc
            feeds["token_type_ids"] = np.zeros_like(input_ids)
            try:
                outputs = self._session.run(None, feeds)
            except Exception as retry_exc:
                raise EmbeddingError(
                    f"ONNX 推理失败：{retry_exc}", code="device.oom"
                ) from retry_exc
        hidden = np.asarray(outputs[0])
        pooled = self._pool(hidden, attention)
        if self._truncate_dim and pooled.shape[1] > self._truncate_dim:
            # Matryoshka：前 N 维保留原语义，截断后仍可用（再归一化即可）
            pooled = pooled[:, : self._truncate_dim]
        if self._normalize:
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            pooled = pooled / norms
        return [[float(value) for value in row] for row in pooled]

    def _pool(self, hidden: Any, attention: Any) -> Any:
        """按 artifact 声明的策略做 pooling。"""
        import numpy as np

        if self._pooling == POOLING_CLS:
            return hidden[:, 0, :]
        mask = np.asarray(attention, dtype=np.float32)[:, :, None]
        summed = (hidden * mask).sum(axis=1)
        counts = np.clip(mask.sum(axis=1), 1e-9, None)
        return summed / counts


__all__ = ["EmbeddingError", "OnnxEmbedding", "create"]
