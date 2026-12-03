"""chat 模块的可调参数（`data/config/chat.toml`）。

从 `chat/session.py` 抽出的纯配置入口：`load_all()` 只 import 这里，
不会把 chat 的对话逻辑 / 人设解析带进设置页。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass

from loguru import logger

from ..infra.toml import config_path, load_config


@dataclass
class ChatConfig:
    """chat 模块可调参数（data/config/chat.toml）。"""

    # LLM 采样参数：None = 不传（由提供方决定默认值）
    temperature: float | None = None  # 采样温度，0=确定性，1=随机性较高
    top_p: float | None = None  # 核采样概率质量，0.9=从前 90% token 采样
    log_rotation_bytes: int = 10 * 1024 * 1024
    tool_result_preview_len: int = 60
    # 默认角色 cid（None = 自动：空目录播种默认角色，否则用最早创建的那个）
    character: str | None = None


def get_chat_config() -> ChatConfig:
    """加载 chat 配置（`session` 模块启动时读一次）。"""
    return load_config(ChatConfig(), "chat.toml")


@dataclass
class MultimodalImageConfig:
    """[image] 表：图片发送模式。"""

    send_original: bool = False  # false = 预处理预览（默认）；true = 原图直发


@dataclass
class MultimodalCaptionConfig:
    """[image_caption] 表：图片转述（无视觉模型时的降级通路，默认关）。"""

    enabled: bool = False
    provider: str = ""  # 视觉模型所在 provider；空 = 未配置
    model: str = ""  # 视觉模型名；空 = 未配置
    prompt: str = ""  # 留空 = 内置中文描述提示词


@dataclass
class MultimodalConfig:
    """multimodal.toml（随档）：多模态发送配置。"""

    image: MultimodalImageConfig
    image_caption: MultimodalCaptionConfig


def get_multimodal_config() -> MultimodalConfig:
    """加载 multimodal 配置（嵌套表；通用 load_config 只映射顶层键，故这里专用解析）。"""
    config = MultimodalConfig(
        image=MultimodalImageConfig(),
        image_caption=MultimodalCaptionConfig(),
    )
    path = config_path("multimodal.toml")
    if path is None:
        return config
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        logger.warning(f"multimodal.toml 解析失败，使用默认值: {e}")
        return config
    except OSError as e:
        logger.warning(f"multimodal.toml 读取失败，使用默认值: {e}")
        return config
    image = data.get("image")
    if isinstance(image, dict) and isinstance(image.get("send_original"), bool):
        config.image.send_original = image["send_original"]
    caption = data.get("image_caption")
    if isinstance(caption, dict):
        for key in ("enabled", "provider", "model", "prompt"):
            if key in caption:
                setattr(config.image_caption, key, caption[key])
    # 必填缺失 = 功能不可用 + error 日志（不静默用残缺配置）
    caption = config.image_caption
    if caption.enabled and (not caption.provider or not caption.model):
        logger.error(
            "multimodal.toml 开启了图片转述但 provider / model 为空，转述功能不可用，按关闭处理"
        )
        config.image_caption.enabled = False
    return config
