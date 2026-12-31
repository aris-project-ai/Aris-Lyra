"""搜索引擎池：Bing 直连 / Tavily 兼容 API / 通用 MCP，顺序由注册表决定。

定案与形状详见 base.py 顶部注释；注册表契约见 registry.py 顶部注释；
演进史见 docs/forAiDoc/WEB-SEARCH.md：
- 引擎只吐归一化 `Result`，渲染归壳层（`behavior/tools/web_search.py`）；
- 失败带 provider 元数据；429 冷却 + 单查询 attempted 防回环；
- 顺序 = `<data>/config/search_engines.toml` 的写盘顺序（`auto` 按语言分流）。
"""

from __future__ import annotations

from .base import (
    COOLDOWN_DEFAULT_SECONDS,
    EngineFailure,
    Result,
    SearchAllFailed,
    SearchConfig,
    apply_cooldown,
    attempt_search,
    engine_cooling,
    ordered_engines,
    search_config,
)
from .registry import (
    AUTO_ID,
    BING_ID,
    CONFIG_NAME,
    KIND_API,
    KIND_BUILTIN,
    KIND_MCP,
    SearchEngine,
    availability,
    default_engines,
    load_engines,
    register_search_services,
    registry_path,
    resolve_order,
    save_engines,
)
from .render import RECENT_RESULTS, render_results

__all__ = [
    "AUTO_ID",
    "BING_ID",
    "CONFIG_NAME",
    "COOLDOWN_DEFAULT_SECONDS",
    "KIND_API",
    "KIND_BUILTIN",
    "KIND_MCP",
    "RECENT_RESULTS",
    "EngineFailure",
    "Result",
    "SearchAllFailed",
    "SearchConfig",
    "SearchEngine",
    "apply_cooldown",
    "attempt_search",
    "availability",
    "default_engines",
    "engine_cooling",
    "load_engines",
    "ordered_engines",
    "register_search_services",
    "registry_path",
    "render_results",
    "resolve_order",
    "save_engines",
    "search_config",
]
