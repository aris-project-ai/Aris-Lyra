"""inference 模块的可调参数（优先级：代码内默认值 < `<data>/config/inference.toml`）。

归属：**全局配置**（`<data>/config/inference.toml` 根，不随配置档）。理由——
`pgdata` / `models` / `runtime` 都是**这台机器**的事实，配置档只切「角色怎么说、怎么记」
（见 `docs/forAiDoc/CONFIG.md` 与 `infra/profile.py` 的 `GLOBAL_FILES`）。

阈值一律给**扁平键**，不做「轻 / 标准 / 深」预设层（AGENTS §6「配置」）。
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from ..infra.toml import load_config


@dataclass
class InferenceConfig:
    """inference 模块配置。"""

    # 默认 embedding 模型（artifact id）；空 = 用内置推荐清单的第一项
    default_embedding_model: str = ""
    # 下载来源：modelscope（国内直连）/ huggingface
    download_source: str = "modelscope"
    # 模型下载镜像（空 = 用官方源）：与 pip 索引分开，模型与 wheel 是两套 CDN
    download_mirror: str = ""
    # pip 索引（空 = PyPI 官方）：装运行时用；国内直连 PyPI 常常几十秒一个请求
    pip_index: str = ""
    # 离线模式：禁止任何自动下载（缺什么直接报错）
    offline: bool = False
    # CPU 推理线程数（0 = 自动：核数一半、上限 8）
    cpu_threads: int = 0
    # 一次喂多少条给 embedding（批量吞吐）
    embedding_batch_size: int = 16
    # 推理设备：auto（按可用 EP 挑）/ cpu / cuda / openvino / directml（仅 Windows）
    # **只对 ONNX 类后端有意义**；llama.cpp 的设备由安装的变体决定。
    device: str = "auto"
    # 显存预算（MB）；0 = 自动探测，不落盘
    max_vram_mb: int = 0
    # 按需加载的模型空闲多久卸载（分钟；0 = 不自动卸）
    idle_unload_min: int = 10
    # worker 崩溃自动重启次数与统计窗口（秒）
    worker_restart_max_attempts: int = 3
    worker_restart_window_s: int = 600
    # 是否把对话正文写进日志（默认否：只写运维事实）
    log_chat_content: bool = False


@lru_cache
def get_inference_config() -> InferenceConfig:
    """加载 inference 配置单例。"""
    return load_config(InferenceConfig(), "inference.toml")


__all__ = ["InferenceConfig", "get_inference_config"]
