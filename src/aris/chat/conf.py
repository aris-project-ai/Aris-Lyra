"""chat 模块的可调参数（`data/config/chat.toml`）。

从 `chat/session.py` 抽出的纯配置入口：`load_all()` 只 import 这里，
不会把 chat 的对话逻辑 / 人设解析带进设置页。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..infra.toml import load_config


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
