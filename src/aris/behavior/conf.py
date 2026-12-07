"""behavior 模块的可调参数。

- `chat.toml`：agent loop 的 `max_rounds`（`LoopConfig`）
- `search.toml`：联网搜索（`SearchConfig`）与 `http_request` 工具（`HttpRequestConfig`）
- `tools.toml`：工具开关（`ToolsConfig`，只记关闭项）

`behavior/conf.py` 是纯配置入口：`load_all()` 只 import 这里。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Literal

from ..infra.config_items import Item


@dataclass
class LoopConfig:
    """agent loop 可调参数（data/config/chat.toml）。"""

    max_rounds: int = 8

    # --- 工具循环（§3.9，S7 落地）---
    eager: Literal["wait", "native", "auto", "manual"] = "native"  # §3.9 eager 四模式
    tool_call_concurrency: Annotated[int, Item(experimental=True)] = 1  # 1=串行；0=不限；≥2=上限
    tool_timeout_s: int = 120  # 单工具全局超时秒；0=不限；per-tool timeout_s 覆盖
    tool_result_max_chars: int = 20000  # 全局结果截断；0=不截断；per-tool 覆盖


@dataclass
class SearchConfig:
    """联网搜索可调参数（data/config/search.toml；shell 与引擎共用）。

    引擎顺序 / 启停 / 增删在 data/config/search_engines.toml（见 search/registry.py），
    不在这里重复。
    """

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
    """读 tools.toml（缺失 / 损坏按「全开」处理）。

    TOML 形状是 `[disabled] tools = [...]`（表 + 数组，不是扁平键），
    所以不用通用 `load_config`，直接读表里的 `disabled.tools`。
    """
    import tomllib

    from ..infra.toml import config_path

    path = config_path("tools.toml")
    if path is None:
        return ToolsConfig()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return ToolsConfig()
    table = data.get("disabled")
    if not isinstance(table, dict):
        return ToolsConfig()
    raw = table.get("tools")
    if not isinstance(raw, list):
        return ToolsConfig()
    names = [str(name) for name in raw if isinstance(name, str) and name.strip()]
    return ToolsConfig(disabled=names)
