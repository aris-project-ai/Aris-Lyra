"""真模型测试的共用取值（C 类，默认 skip）。"""

from __future__ import annotations

import os


def live_model() -> str:
    """真模型引用：环境变量 ARIS_LIVE_MODEL，缺省用本机 Ollama 的 MiniCPM5。"""
    return os.environ.get("ARIS_LIVE_MODEL", "ollama/openbmb/minicpm5-2b:latest")


__all__ = ["live_model"]
