"""chat 模块的可调参数（`<data>/config/chat.toml`）。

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
    """chat 模块可调参数（<data>/config/chat.toml）。"""

    # LLM 采样参数：None = 不传（由提供方决定默认值）
    temperature: float | None = None  # 采样温度，0=确定性，1=随机性较高
    top_p: float | None = None  # 核采样概率质量，0.9=从前 90% token 采样
    log_rotation_bytes: int = 10 * 1024 * 1024
    tool_result_preview_len: int = 60
    # 默认角色 cid（None = 自动：空目录播种默认角色，否则用最早创建的那个）
    character: str | None = None

    # --- 会话轮换（§4.4）：空闲超限换新会话（吃 prompt cache，故跨天复用） ---
    session_idle_hours: int = 24  # 空闲上限（小时）；配置上限 120，超出按 120 处理

    # --- 入站攒批（§4.4）：缓冲 / 封批 / 合并请求 ---
    buffer_scope: str = "per_chat"  # per_chat = 每来源一份缓冲；session = 整会话一份
    batch_window: float = 1.5  # 静默封批窗口（秒）；仅对「非即时发车」的缓冲生效
    batch_max_messages: int = 8  # 攒满即封（0 = 关闭该项）
    batch_max_tokens: int = 4000  # 攒满即封（token 估算；0 = 关闭该项；与上一项至少开一个）

    # --- 批间打断（S11.2.5）：输出中被新封批打断当前轮（详见 S11.2.5 施工文档） ---
    interrupt_enabled: bool = True  # 总开关；false = 行为回到 §8.9（输出中一律排队不打断）
    interrupt_max_per_turn: int = 3  # 每条 ask 允许打断次数；0 = 关闭打断

    # --- 入口背压（§4.4）：待处理缓冲超限丢最旧 ---
    queue_max_messages: int = 200  # 待处理缓冲上限（条）；超出丢最旧、不拒新消息
    queue_overflow_preview_len: int = 160  # 被丢消息保留的预览长度（字符）
    queue_overflow_max_entries: int = 50  # 溢出块里最多保留的预览条数

    # --- 时间感知（§4.4）：只在间隔超限时注入，只进请求副本 ---
    time_gap_minutes: int = 10  # 相邻消息时间差超过该值（分钟）就在消息前插时间行；0 = 关闭
    time_awareness_enabled: bool = False  # 总开关：超过刷新间隔才补时间
    time_awareness_refresh_minutes: int = 30  # 「知道当前时间」的保鲜期
    time_awareness_show_timezone: bool = False  # 时间行是否附 UTC 偏移

    # --- JSONL 留档（§4.4 三层存储）：先 JSONL 后 PG ---
    history_jsonl_enabled: bool = True
    history_jsonl_max_bytes: int = 33554432  # 单个 part 上限（32 MiB），超过切 part-002...


def get_chat_config() -> ChatConfig:
    """加载 chat 配置（`session` 模块启动时读一次）。"""
    config = load_config(ChatConfig(), "chat.toml")
    if config.session_idle_hours > 120:  # 契约上限 5 天（§4.4）；超出按上限处理
        logger.warning(
            f"chat.toml session_idle_hours={config.session_idle_hours} 超过上限 120，按 120 处理"
        )
        config.session_idle_hours = 120
    if config.session_idle_hours <= 0:
        raise ValueError(
            f"chat.toml session_idle_hours 必须为正整数，得到 {config.session_idle_hours}"
        )
    return config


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
    """multimodal.toml：多模态发送配置。"""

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
