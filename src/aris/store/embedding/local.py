"""本地 embedding（主进程内推理）——**S5b 起已停用**。

主进程目标 Python **3.15**：openvino / onnxruntime / torch 都没有 cp315 wheel
（OpenVINO 只到 cp314），所以**向量计算不能留在主进程**。

S5b 之后本地推理统一走 `inference` 模块的独立 worker（Python 3.13）：
`store` 经总线调 `inference.embed` 取向量。本文件保留只为兼容旧的调用点，
`embed()` / `warmup()` 会直接抛 EmbeddingError 说明去向。

若确实要在 3.14 及以下临时跑主进程推理，可装 `embedding-legacy` 组
（`uv sync --group embedding-legacy`），但**不要再往这条路径加功能**。
"""

from __future__ import annotations

import os
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

from loguru import logger

from ...infra.components import BEKKO_A25M
from ..conf import get_store_config
from .base import EmbeddingError

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

# 模型身份与维度的事实来源：infra/components.py（版本 / revision / 维度只在那里改）
DEFAULT_MODEL = BEKKO_A25M.repo
OPENVINO_FILE = "openvino/openvino_model.xml"
BEKKO_A25M_DIM = BEKKO_A25M.dimension


class LocalBekkoProvider:
    """本地 Bekko 提供方：进程内推理，常驻内存（约 1.5 GiB）。"""

    def __init__(
        self,
        model_id: str = DEFAULT_MODEL,
        *,
        data_dir: Path | None = None,
        batch_size: int = 16,
        truncate_dim: int | None = None,
    ) -> None:
        self._model_id = model_id
        self._batch_size = batch_size
        self._truncate_dim = truncate_dim
        self._model: SentenceTransformer | None = None  # 懒加载：首次 embed 才真正加载
        self._lock = Lock()
        self._hf_home = (Path(data_dir) if data_dir else _data_dir()) / "models"

    @property
    def name(self) -> str:
        """提供方标识。"""
        return f"local:{self._model_id.rsplit('/', 1)[-1]}"

    @property
    def dimension(self) -> int:
        """向量维度（截断时以截断维度为准）。"""
        return self._truncate_dim or BEKKO_A25M_DIM

    def embed(self, texts: list[str]) -> list[list[float]]:
        """批量编码；空输入直接返回空列表（不加载模型）。

        S5b 起主进程不再装本地推理依赖：这里直接报错并指路 inference worker。
        """
        if not texts:
            return []
        self._raise_moved()
        self._load()
        model = self._model
        assert model is not None
        try:
            if self._truncate_dim:
                vectors = model.encode(
                    texts, batch_size=self._batch_size, truncate_dim=self._truncate_dim
                )
            else:
                vectors = model.encode(texts, batch_size=self._batch_size)
        except Exception as exc:  # 推理期异常统一转成可读错误
            raise EmbeddingError(f"本地 embedding 编码失败：{exc}") from exc
        return [[float(x) for x in vec] for vec in vectors]

    def _raise_moved(self) -> None:
        """本地推理已迁到 inference worker：给可操作的错误而不是 ImportError。"""
        raise EmbeddingError(
            "本地 embedding 已改为独立 worker（主进程 Python 3.15 没有 "
            "onnxruntime / openvino 的 wheel）。当前版本尚未接入 inference worker，"
            "如需临时使用请安装 embedding-legacy 组并回退到 Python 3.14。"
        )

    def _load(self) -> None:
        """加载模型（线程安全，只加载一次）。"""
        self._raise_moved()
        with self._lock:
            if self._model is not None:
                return
            self._prepare_env()
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise EmbeddingError(
                    f"本地 embedding 依赖不可用（{exc}）：请运行 uv sync 安装 embedding 组"
                ) from exc
            target = self._target()
            logger.info(f"加载本地 embedding 模型 {target}（首次含下载需数分钟）...")
            # 默认模型锁 commit：HF 上 main 随时会变，跟 tag 也能被推；
            # 只有解析到仓库 id（需要联网取模型）时才传 revision，本地目录 / 缓存快照不传。
            revision = BEKKO_A25M.revision if target == BEKKO_A25M.repo else None
            try:
                self._model = SentenceTransformer(
                    target,
                    backend="openvino",
                    device="cpu",
                    cache_folder=str(self._hf_home),
                    revision=revision,
                    model_kwargs={"file_name": OPENVINO_FILE, "device": "CPU"},
                )
            except Exception as exc:
                raise EmbeddingError(f"加载模型 {self._model_id} 失败：{exc}") from exc
            logger.success(f"本地 embedding 就绪（{self.dimension} 维）")

    def warmup(self) -> None:
        """预热：提前把模型加载进内存（`aris serve` 启动时后台调用）。

        懒加载会让**首个**检索或工具调用等上约 20s，容易顶穿调用方 timeout，
        故由 serve 在启动阶段后台预热；此方法本身是阻塞的，调用方自行放线程。
        """
        self._load()

    def _target(self) -> str:
        """模型来源：本地目录 > HF 缓存快照 > 仓库 id（最后才联网）。"""
        local_dir = self._hf_home / self._model_id
        if local_dir.is_dir():
            return str(local_dir)
        snapshot = self._cached_snapshot()
        if snapshot is not None:
            return str(snapshot)
        return self._model_id

    def _cached_snapshot(self) -> Path | None:
        """在 HF 缓存布局里找可用的 snapshot 目录。

        HuggingFace 的缓存是 ``models--org--name/snapshots/<rev>``，不是
        ``<name>`` 这种平铺目录；直接传仓库 id 会让 sentence-transformers
        在加载前请求远程文件列表，离线时卡住。

        默认模型**只认清单钉的 commit**：缓存里正好有它就走本地，没有就交回仓库 id
        让 sentence-transformers 联网取同一个 commit——不拿别的快照顶替，否则锁 revision 就失效了。
        用户自己换的模型没有清单约束，退回原来的「refs/main → 任意快照」逻辑。
        """
        repo_dir = self._hf_home / f"models--{self._model_id.replace('/', '--')}"
        if self._model_id == BEKKO_A25M.repo:
            pinned = repo_dir / "snapshots" / BEKKO_A25M.revision
            return pinned if (pinned / "modules.json").is_file() else None

        candidates: list[Path] = []
        ref = repo_dir / "refs" / "main"
        if ref.is_file():
            try:
                revision = ref.read_text(encoding="utf-8").strip()
            except OSError:
                revision = ""
            if revision:
                candidates.append(repo_dir / "snapshots" / revision)
        snapshots = repo_dir / "snapshots"
        if snapshots.is_dir():
            candidates.extend(sorted(snapshots.iterdir(), reverse=True))
        for candidate in candidates:
            if (candidate / "modules.json").is_file():
                return candidate
        return None

    def _prepare_env(self) -> None:
        """把 HF 缓存收进项目 data/（在 import/加载模型之前设置才生效）。"""
        self._hf_home.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("HF_HOME", str(self._hf_home))
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        # OpenVINO 遥测默认往 `$HOME/intel` 写 consent 文件；HOME 不可写（只读挂载 /
        # 容器）时会刷 warning。官方 opt-out 是写 consent 文件，环境变量在部分版本
        # 有效，这里一并设上；仍有 warning 属无害噪音（数据不会外发）。
        os.environ.setdefault("OV_TELEMETRY_OPT_OUT", "1")
        os.environ.setdefault("OPENVINO_TELEMETRY_OPT_OUT", "1")


def _data_dir() -> Path:
    """取全局配置里的数据目录（延迟 import，避免配置层反向依赖本模块）。"""
    from ...infra.settings import get_settings

    return Path(get_settings().data_dir)


def provider_from_config() -> LocalBekkoProvider:
    """按 `data/config/store.toml` 建本地提供方实例。"""
    cfg = get_store_config()
    return LocalBekkoProvider(
        cfg.local_model,
        batch_size=cfg.batch_size,
        truncate_dim=cfg.truncate_dim,
    )
