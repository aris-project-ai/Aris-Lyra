"""serve 模块的可调参数（优先级：代码内默认值 < `<data>/config/serve.toml`）。

只放**真正可调**的启动编排开关（见 docs/forAiDoc/SERVE.md 第 6 节）；具体步骤的
行为归各模块自己，这里不重复配置它们的参数。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache

from ..infra.toml import load_config


class StartupMode(StrEnum):
    """重资源启动策略：每次启动 / 按需启动 / 使用时启动（S10.6）。"""

    ALWAYS = "always"
    ON_DEMAND = "on_demand"
    LAZY = "lazy"


@dataclass
class ServeConfig:
    """启动编排可调参数。"""

    # 重资源（便携 PG / 本地模型运行时 / 记忆）的启动策略
    startup_mode: StartupMode = StartupMode.ON_DEMAND
    # 退出时是否停掉「本次自启的」数据库（原本就在跑的不动）
    stop_db_on_exit: bool = True
    # 是否把 WebUI 一并拉起（host / port 仍归 <data>/config/webui.toml）
    web_enabled: bool = True
    # 默认跳过的步骤名（CLI --skip 追加）
    skip: list[str] = field(default_factory=list)


@lru_cache
def get_serve_config() -> ServeConfig:
    """加载启动编排配置单例；startup_mode 非法即报错，不静默兜底。"""
    config = load_config(ServeConfig(), "serve.toml")
    mode = config.startup_mode
    if not isinstance(mode, str) or mode not in {item.value for item in StartupMode}:
        raise ValueError(
            f"serve.toml 的 startup_mode 非法：{mode!r}；可选：always / on_demand / lazy"
        )
    config.startup_mode = StartupMode(mode)
    return config


__all__ = ["ServeConfig", "StartupMode", "get_serve_config"]
