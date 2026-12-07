"""store 模块的可调参数（优先级：代码内默认值 < `<data>/config/store.toml`）。

遵循配置体系收口原则（见 `docs/forAiDoc/CONFIG.md`）：只放**真正可调**的参数，
provider 之类的逻辑类型留在代码里；密钥一律走 <data>/config/secrets.toml。

**embedding 相关参数已迁到 `inference.toml`**（S5b）：向量计算归 `inference` 的 worker，
`store` 只保留表结构与向量读写。剩下的 `embedding_provider` 仅用于「inference 不可用」
时给出可读错误，不再是真正可切换的开关。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

from ..infra.toml import load_config


@dataclass
class StoreConfig:
    """store 模块配置。"""

    # 连接池（§3.7）：borrow 超时固定 5 秒（见 store/pool.py），这里只调大小
    pool_min: int = 1
    pool_max: int = 8
    pool_timeout: float = 5.0
    # 外部组件镜像（只换下载地址，sha256 仍取 infra/components.py）：
    # "<id>" = 镜像目录（自动拼官方文件名）；"<id>.<platform>" = 完整 URL 精确覆盖
    mirror: dict[str, str] = field(default_factory=dict)


@lru_cache
def get_store_config() -> StoreConfig:
    """加载 store 配置单例。"""
    return load_config(StoreConfig(), "store.toml")
