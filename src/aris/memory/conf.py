"""memory 模块的可调参数（`<data>/config/memory.toml`）。

只放**用户真会改、且改了不会搞坏内部实现**的键（MEMORY.md §4.7「用户可设置项」）；
衰减常数（消失阈值 8 / 关键阈值 512 / 封顶 2048 / 三条半衰期）**留代码常量**——
调坏的表现是「记忆一夜全没」，不是可调项。

全部数值键都是**扁平键**，不造「轻 / 标准 / 深」预设层（AGENTS §6 配置）。
设置页默认隐藏，由记忆 tab 的「高级记忆参数」统一放出（见 `Item(advanced=True)`）；
CLI 用 `aris config show memory` 照常可见。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Annotated

from ..infra.config_items import Item
from ..infra.toml import load_config

_ADV = Item(advanced=True)


@dataclass
class WeightConfig:
    """权重与晋升（MEMORY.md §4）。"""

    important_threshold: Annotated[float, Item(advanced=True, min=0.0, max=1.0)] = 0.8
    promote_window_days: Annotated[int, Item(advanced=True, min=1)] = 30
    promote_distinct_days: Annotated[int, Item(advanced=True, min=5, max=7)] = 5


@dataclass
class InjectConfig:
    """常驻四块的配额（MEMORY.md §6.1）。"""

    key_max: Annotated[int, Item(advanced=True, min=0)] = 7
    event_max: Annotated[int, Item(advanced=True, min=0)] = 10
    event_days: Annotated[int, Item(advanced=True, min=0)] = 14
    event_fallback_count: Annotated[int, Item(advanced=True, min=0)] = 5
    people_max: Annotated[int, Item(advanced=True, min=0)] = 6
    people_block_max_chars: Annotated[int, Item(advanced=True, min=0)] = 900
    people_card: Annotated[bool, Item(advanced=True)] = True
    fortnightly: Annotated[bool, Item(advanced=True)] = True
    owner_label: Annotated[str, Item(advanced=True)] = "主人"  # 归属卡标题文案（§6.1）


@dataclass
class RetrievalConfig:
    """检索参数（MEMORY.md §7.1；中间分不暴露给用户）。"""

    rrf_k: Annotated[int, Item(advanced=True, min=1)] = 60
    weight_lambda: Annotated[float, Item(advanced=True, min=0.0, max=1.0)] = 0.7
    mmr_lambda: Annotated[float, Item(advanced=True, min=0.0, max=1.0)] = 0.7
    fallback_hours: Annotated[int, Item(advanced=True, min=4, max=12)] = 6
    random_recall_hours_min: Annotated[int, Item(advanced=True, min=1)] = 2
    random_recall_hours_max: Annotated[int, Item(advanced=True, min=1)] = 6


@dataclass
class CardConfig:
    """人物卡（MEMORY.md §5.4）。"""

    collapse_below: Annotated[int, Item(advanced=True, min=0, max=100)] = 20
    prominent_count: Annotated[int, Item(advanced=True, min=0)] = 15


@dataclass
class ExtractConfig:
    """事件抽取（MEMORY.md §9.1）。"""

    max_rounds: Annotated[int, Item(advanced=True, min=1)] = 4
    max_events: Annotated[int, Item(advanced=True, min=1)] = 60
    trigger_rounds: Annotated[int, Item(advanced=True, min=1)] = 10


@dataclass
class NotesConfig:
    """角色笔记（MEMORY.md §7.4）。"""

    max_count: Annotated[int, Item(advanced=True, min=1)] = 500
    max_chars: Annotated[int, Item(advanced=True, min=1)] = 4000


@dataclass
class StorageConfig:
    """保留期（MEMORY.md §10 / §12.1）。"""

    retention_days: Annotated[int, Item(advanced=True, min=0, max=30)] = 7
    hits_retention_days: Annotated[int, Item(advanced=True, min=1)] = 90


@dataclass
class FortnightlyConfig:
    """两周记（MEMORY.md §9.3）。"""

    enabled: Annotated[bool, Item(advanced=True)] = True
    # 两周记专用模型（空 = 沿解析链：角色两周记模型 → 角色模型 → 本键 → 全局默认）
    model: Annotated[str, Item(advanced=True)] = ""
    max_rounds: Annotated[int, Item(advanced=True, min=1)] = 6
    max_chars: Annotated[int, Item(advanced=True, min=1)] = 1200


@dataclass
class ChunkConfig:
    """语义块切分信号（MEMORY.md §10）：条数或 token 到线就回退最近安全边界。"""

    max_messages: Annotated[int, Item(advanced=True, min=1)] = 30
    max_tokens: Annotated[int, Item(advanced=True, min=1)] = 4000


@dataclass
class MemoryConfig:
    """记忆模块配置根（`memory.toml`）。"""

    weight: WeightConfig = field(default_factory=WeightConfig)
    inject: InjectConfig = field(default_factory=InjectConfig)
    retrieval: RetrievalConfig = field(default_factory=RetrievalConfig)
    card: CardConfig = field(default_factory=CardConfig)
    extract: ExtractConfig = field(default_factory=ExtractConfig)
    notes: NotesConfig = field(default_factory=NotesConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    fortnightly: FortnightlyConfig = field(default_factory=FortnightlyConfig)
    chunks: ChunkConfig = field(default_factory=ChunkConfig)


@lru_cache
def get_memory_config() -> MemoryConfig:
    """加载记忆配置单例。"""
    return load_config(MemoryConfig(), "memory.toml")


__all__ = [
    "CardConfig",
    "ChunkConfig",
    "ExtractConfig",
    "FortnightlyConfig",
    "InjectConfig",
    "MemoryConfig",
    "NotesConfig",
    "RetrievalConfig",
    "StorageConfig",
    "WeightConfig",
    "get_memory_config",
]
