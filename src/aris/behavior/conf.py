"""behavior 模块的可调参数。

- `chat.toml`：agent loop 的 `max_rounds`（`LoopConfig`）
- `search.toml`：联网搜索（`SearchConfig`）与 `http_request` 工具（`HttpRequestConfig`）
- `tools.toml`：工具开关（`ToolsConfig`，只记关闭项）

`behavior/conf.py` 是纯配置入口：`load_all()` 只 import 这里。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..infra.toml import load_config


@dataclass
class LoopConfig:
    """agent loop 可调参数（data/config/chat.toml）。"""

    max_rounds: int = 8


@dataclass
class SearchConfig:
    """联网搜索可调参数（data/config/search.toml；shell 与引擎共用）。"""

    prefer_engine: str = "bing"
    timeout_seconds: float = 15.0
    results_count: int = 5
    snippet_max_len: int = 200
    webopen_timeout_seconds: float = 20.0
    webopen_max_chars: int = 4000


@dataclass
class HttpRequestConfig:
    """http_request 工具可调参数（data/config/search.toml）。"""

    http_request_max_chars: int = 4000
    http_request_timeout_seconds: float = 20.0


@dataclass
class ToolsConfig:
    """工具开关（data/config/tools.toml）：只记关闭项，缺失 = 全开。"""

    disabled: list[str] = field(default_factory=list)


def load_tools_config() -> ToolsConfig:
    """读 tools.toml（缺失 / 损坏按「全开」处理）。"""
    return load_config(ToolsConfig(), "tools.toml")
