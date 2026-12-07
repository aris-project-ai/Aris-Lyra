"""真模型验证（C 类，默认 skip）：需要本地 Ollama 或开发者提供 API。

运行：ARIS_LIVE=1 uv run pytest tests/live -m live -q
不进全量测试（`bash scripts/check.sh` 默认跳过），因为它依赖外部模型与真实耗时。

这些用例只验证「依赖模型基础能力 + 我们的提示词」的部分（工具调用、结构化输出、
阈值触发），**不验证扮演体验**（像不像她、语气如何）——那不进任何验收。
"""

from __future__ import annotations

import os

import pytest

# 整目录默认跳过：只有显式 ARIS_LIVE=1 时才收集执行
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("ARIS_LIVE") != "1",
        reason="真模型测试：设 ARIS_LIVE=1 才跑（默认 skip，不进全量）",
    ),
]


def live_model() -> str:
    """真模型引用：环境变量 ARIS_LIVE_MODEL，缺省用本机 Ollama 的 MiniCPM5。"""
    return os.environ.get("ARIS_LIVE_MODEL", "ollama/openbmb/minicpm5-2b:latest")
