"""embedding 服务（S5 §8）：经受管 worker 产出向量。

这是 `store.embed` 的真正实现方：`store` 只保留表结构与向量读写，向量计算归这里
（S5 §3「配套」）。主进程不装 onnxruntime / openvino（3.15 没有 wheel）。

**维度不写死 384**：优先取已加载 worker 探测到的维度，其次读 artifact 声明的
`embedding.json` / 推荐清单，最后才回退 384 并记 warning。
"""

from __future__ import annotations

import contextlib
import threading
import uuid
from pathlib import Path
from typing import Any

from loguru import logger

from aris.core.bus.inference.embed import EmbeddingIdentity

from .conf import get_inference_config

# **不设维度回退值**（2026-12-08 明确）：embedding 维度是**模型身份的一部分**，
# 不是项目常量。写死一个「兜底 384」会让换模型时静默建出错误的表宽，
# 而错误要到第一次写入向量才暴露。
#
# 推导顺序：已加载的 worker → 配置指定的模型 → 已下载的模型 → 推荐清单默认项。
# **全都拿不到就报错**——「不知道为什么没模型」要当场说清楚，不能猜一个数字继续跑。


class EmbeddingError(RuntimeError):
    """embedding 不可用或编码失败（依赖缺失 / 模型未下载 / worker 起不来）。"""

    def __init__(self, message: str, *, code: str = "model.error") -> None:
        self.code = code
        super().__init__(message)


class EmbeddingService:
    """一个常驻的 embedding worker（embedding 不自动卸载，S5 §7）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client: Any = None
        self._worker: Any = None
        self._dimension = 0
        self._model = ""
        self._state: dict[str, Any] = {"status": "idle", "detail": "未预热"}

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """预热 / 就绪状态（不触发加载）。"""
        with self._lock:
            return dict(self._state)

    @property
    def model(self) -> str:
        """已加载的模型 id（未加载为空串）。"""
        with self._lock:
            return self._model

    @property
    def dimension(self) -> int:
        """当前维度（未加载时按配置 / 清单推导，不加载模型）。"""
        with self._lock:
            if self._dimension:
                return self._dimension
        return self._declared_dimension()

    def _declared_dimension(self) -> int:
        """不加载模型地推导维度：配置 → 已下载模型 → 推荐清单。

        **拿不到就报错，不猜**：维度决定建表时的 `vector(N)`，猜错会建出错误的表，
        而错误要到第一次写入向量才暴露——那时已经很难定位了。
        """
        from .catalog import models, recommended

        cfg = get_inference_config()
        wanted = cfg.default_embedding_model.strip()
        entry = models.read_entry(wanted) if wanted else None
        if entry is None:
            entries = [item for item in models.list_entries() if "embedding" in item.capabilities]
            entry = entries[0] if entries else None
        if entry is not None:
            meta = _artifact_meta(entry)
            dimension = int(meta.get("dimension", 0) or 0)
            if dimension:
                return dimension
        fallback = recommended.default_embedding()
        dimension = int(fallback.dimension or 0)
        if dimension:
            return dimension
        raise EmbeddingError(
            "拿不到 embedding 维度：没有已加载的模型、没有配置默认模型、也没有已下载的模型。"
            "请先 `aris llm` / 本地模型页添加并下载一个 embedding 模型——"
            "维度是模型的身份，不能猜。",
            code="model.dimension_unknown",
        )

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def ensure_loaded(self) -> None:
        """确保 worker 与模型就位（幂等；并发只加载一次）。"""
        with self._lock:
            if self._client is not None and self._dimension:
                return
            self._state = {"status": "warming", "detail": "正在启动 embedding worker"}
            try:
                self._load_locked()
            except Exception as exc:
                self._state = {"status": "failed", "detail": str(exc)}
                raise
            self._state = {
                "status": "ready",
                "detail": f"{self._model}（{self._dimension} 维）",
            }

    def _load_locked(self) -> None:
        """（持锁）挑模型 → 起 worker → 加载 artifact → 探测维度。"""
        from .runtime.layout import current_version, path_for
        from .worker.client import WorkerClient
        from .worker.managed import ManagedWorker, cleanup_orphans

        entry, artifact_dir = self._pick_model()
        cleanup_orphans()

        version = current_version("onnx_runtime", "cpu") or "default"
        runtime = path_for("onnx_runtime", "cpu", version)
        worker = ManagedWorker(
            backend="onnx_runtime",
            runtime=runtime,
            model_dir=artifact_dir,
            name=f"embed-{uuid.uuid4().hex[:8]}",
        )
        socket_path = worker.start()
        client = WorkerClient(socket_path)
        # 握手拿到的是**加载前**的能力表（此时 worker 还不知道要跑什么模型），
        # 真正的能力要等 `load` 之后由 `loaded.capabilities` 给。这里只做存活性校验。
        client.connect()

        cfg = get_inference_config()
        replies = client.request(
            {
                "type": "load",
                "model": str(artifact_dir),
                "params": {
                    "batch_size": cfg.embedding_batch_size,
                    "threads": cfg.cpu_threads,
                    "device": cfg.device,
                },
            },
            timeout_s=600.0,
            reply_type="loaded",
        )
        loaded = replies[0] if replies else {}
        capabilities = loaded.get("capabilities") or {}
        if not capabilities.get("embedding"):
            client.close()
            worker.stop()
            raise EmbeddingError(
                "模型加载后未声明 embedding 能力（不是 embedding 模型？）",
                code="model.not_supported",
            )
        dimension = int(capabilities.get("dimension", 0) or 0)
        if not dimension:
            dimension = self._declared_dimension()
            logger.warning(f"worker 未报维度，按声明值 {dimension} 处理")

        self._client = client
        self._worker = worker
        self._dimension = dimension
        self._model = entry.id if entry is not None else str(artifact_dir)
        logger.success(f"embedding 就绪：{self._model}（{dimension} 维）")

    def _pick_model(self) -> tuple[Any, Path]:
        """挑一个可用的 embedding 模型，返回 (条目, artifact 目录)。"""
        from .catalog import models, recommended

        cfg = get_inference_config()
        wanted = cfg.default_embedding_model.strip()
        entry = models.read_entry(wanted) if wanted else None
        if entry is None:
            entries = models.list_entries()
            candidates = [item for item in entries if "embedding" in item.capabilities]
            entry = candidates[0] if candidates else None
        if entry is not None:
            artifact = entry.artifact()
            if artifact is not None:
                target = models.path_for(entry.id).artifact_dir(artifact.id)
                if target.is_dir():
                    return entry, target
        fallback = recommended.default_embedding()
        raise EmbeddingError(
            f"没有可用的 embedding 模型：先跑 `aris inference models add {fallback.model_id}`",
            code="model.not_found",
        )

    def close(self) -> None:
        """停 worker（收尾用；幂等）。"""
        with self._lock:
            client, worker = self._client, self._worker
            self._client = None
            self._worker = None
            self._dimension = 0
            self._state = {"status": "idle", "detail": "已停止"}
        if client is not None:
            # 收尾阶段不断言协议：worker 已经死了也算正常
            with contextlib.suppress(Exception):
                client.request({"type": "shutdown"}, timeout_s=5.0, reply_type="pong")
            client.close()
        if worker is not None:
            worker.stop()

    # ------------------------------------------------------------------
    # 推理
    # ------------------------------------------------------------------

    def embed(self, texts: list[str]) -> list[list[float]]:
        """批量编码；空输入直接返回空列表（不触发加载）。"""
        if not texts:
            return []
        self.ensure_loaded()
        client = self._client
        if client is None:
            raise EmbeddingError("embedding worker 不可用", code="worker.crashed")
        replies = client.request(
            {"type": "embed", "texts": list(texts)},
            timeout_s=300.0,
            reply_type="embed.result",
        )
        result = replies[0] if replies else {}
        vectors = result.get("vectors") or []
        if len(vectors) != len(texts):
            raise EmbeddingError(
                f"worker 返回 {len(vectors)} 条向量，期望 {len(texts)} 条", code="worker.error"
            )
        return [[float(value) for value in row] for row in vectors]

    def warmup(self) -> None:
        """预热（serve 启动时后台调用）。"""
        self.ensure_loaded()


def _artifact_meta(entry: Any) -> dict[str, Any]:
    """读 artifact 的 `embedding.json`（不存在返回空 dict）。"""
    import json

    from .catalog import models

    artifact = entry.artifact()
    if artifact is None:
        return {}
    path = models.path_for(entry.id).artifact_dir(artifact.id) / "embedding.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


# 进程级单例：embedding 常驻，不随调用反复起 worker（S5 §7「embedding 必预热」）
_service: EmbeddingService | None = None
_service_lock = threading.Lock()


def service() -> EmbeddingService:
    """取 embedding 服务单例。"""
    global _service
    with _service_lock:
        if _service is None:
            _service = EmbeddingService()
        return _service


def embed(texts: list[str]) -> list[list[float]]:
    """总线服务 `inference.embed` 的实现。"""
    return service().embed(texts)


def dimension() -> int:
    """总线服务 `inference.embed.dimension`：不加载模型地给维度。"""
    return service().dimension


def identity() -> EmbeddingIdentity:
    """总线服务 `inference.embed.identity`：当前模型身份（**不加载模型**）。

    优先级：已加载的 worker 报的模型 → `default_embedding_model` → 已下载的第一个
    embedding 模型 → 推荐清单默认项。
    """
    from .catalog import models, recommended
    from .conf import get_inference_config

    service_ = service()
    loaded = service_.model
    cfg = get_inference_config()
    wanted = cfg.default_embedding_model.strip()

    target = loaded or wanted
    entry = models.read_entry(target) if target else None
    if entry is None:
        entries = [item for item in models.list_entries() if "embedding" in item.capabilities]
        entry = entries[0] if entries else None

    if entry is None:
        fallback = recommended.default_embedding()
        meta = fallback.embedding_meta()
        return {
            "provider": "local",
            "model": fallback.model_id,
            "revision": "",
            "dimension": meta.effective_dimension,
            "loaded": False,
            "similarity_floor": meta.similarity_floor,
        }

    artifact = entry.artifact()
    declared = _artifact_meta(entry)
    dimension = int(declared.get("dimension", 0) or 0) or service_.dimension
    return {
        "provider": "local",
        "model": entry.id,
        "revision": artifact.source_revision if artifact is not None else "",
        "dimension": dimension,
        "loaded": bool(loaded),
        # 相似度地板：各向异性导致「语义无关」的余弦也不是 0。调用方判「相关」
        # 必须用它做偏移（相对阈值），拿绝对阈值会把一切都判成相关（MEMORY.md §5.3）。
        "similarity_floor": float(declared.get("similarity_floor", 0.0) or 0.0),
    }


def preload() -> dict[str, Any]:
    """总线服务 `inference.embed_preload`：后台预热，立即返回。"""
    from threading import Thread

    target = service()
    state = target.status()
    if state.get("status") in ("warming", "ready"):
        return state

    def _work() -> None:
        try:
            target.warmup()
        except Exception as exc:  # noqa: BLE001 —— 预热失败只降级，不挂 serve
            logger.warning(f"embedding 预热失败：{exc}")

    Thread(target=_work, name="aris-inference-embed", daemon=True).start()
    return target.status()


def close() -> None:
    """收尾：停 embedding worker。"""
    global _service
    with _service_lock:
        current = _service
        _service = None
    if current is not None:
        current.close()


__all__ = [
    "EmbeddingError",
    "EmbeddingService",
    "close",
    "dimension",
    "embed",
    "preload",
    "service",
]
