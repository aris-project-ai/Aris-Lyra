"""配置模块的固定清单 + `config.items` 总线服务（S1 T1）。

为什么不放 `infra/config_items.py`（见 `docs/process/v1/S1-foundation.md` T1）：

- `infra` 不能 import 业务模块（AGENTS §4）；
- 也不能靠 `serve.assemble()`——它尊重模块开关，关掉的模块根本不会 import，
  `config.items` 就会漏项。

本模块只做 import（触发 `@config_file` 登记），不跑启动步骤、不连库、不联网。
"""

from __future__ import annotations

from typing import Any

from .core import provide
from .infra.config_items import ConfigItem, config_file, iter_items


def load_all() -> list[ConfigItem]:
    """登记并返回全部配置项（不看模块开关；只 import 配置模块，不连库）。"""
    from .behavior.conf import HttpRequestConfig, LoopConfig, SearchConfig
    from .chat.compact_conf import CompactConfig
    from .chat.conf import ChatConfig
    from .core.conf import AuditConfig, NotifyConfig
    from .inference.conf import InferenceConfig
    from .infra import settings as settings_module
    from .infra.logging import LoggingConfig
    from .infra.mirrors import _NetworkFile
    from .knowledge.conf import KnowledgeConfig
    from .mcp.conf import McpConfig
    from .memory.conf import MemoryConfig
    from .serve.conf import ServeConfig
    from .store.conf import StoreConfig
    from .webui.conf import WebUIConfig

    # 一个文件可以挂多个类；表 / 数组字段走专用页面，不进通用设置页
    config_file("chat.toml", scope="profile")(ChatConfig)
    config_file("chat.toml", scope="profile")(LoopConfig)
    config_file("search.toml", scope="profile")(SearchConfig)
    config_file("search.toml", scope="profile")(HttpRequestConfig)
    config_file("audit.toml", scope="profile")(AuditConfig)
    config_file("notify.toml", scope="profile")(NotifyConfig)
    config_file("logging.toml", scope="profile")(LoggingConfig)
    config_file("settings.toml", scope="profile")(settings_module.Settings)
    config_file("store.toml", scope="profile", exclude=("mirror",))(StoreConfig)
    config_file("knowledge.toml", scope="profile")(KnowledgeConfig)
    config_file("compact.toml", scope="profile")(CompactConfig)
    config_file("memory.toml", scope="profile")(MemoryConfig)
    config_file("serve.toml", scope="global", exclude=("skip",))(ServeConfig)
    config_file("webui.toml", scope="global")(WebUIConfig)
    config_file("mcp.toml", scope="global", exclude=("servers",))(McpConfig)
    config_file("inference.toml", scope="global")(InferenceConfig)
    config_file("network.toml", scope="global")(_NetworkFile)

    return list(iter_items())


def config_items() -> list[dict[str, Any]]:
    """总线服务 `config.items`：全部配置项的扁平列表（给设置页 / CLI）。

    每项带 `module` 与 `module_enabled`：模块关掉也照常列出，只做标注。
    """
    from .infra.modules import module_enabled

    enabled_cache: dict[str, bool] = {}
    items: list[dict[str, Any]] = []
    for item in load_all():
        if item.module not in enabled_cache:
            enabled_cache[item.module] = (
                True if item.module == "core" else module_enabled(item.module)
            )
        data = item.as_dict()
        data["module_enabled"] = enabled_cache[item.module]
        items.append(data)
    return items


provide("config.items", config_items)

__all__ = ["config_items", "load_all"]
