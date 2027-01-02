"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.connection.llm.config import LLMModel
    from aris.service.types import JsonObject, JsonValue

from aris.core.bus import service


@service
def add(model_id: str) -> JsonObject:
    """总线服务 `inference.models.add`：下载并登记一个推荐模型（元信息自动写全）。"""
    raise NotImplementedError


@service
def add_custom(model_id: str, **options: JsonValue) -> JsonObject:
    """总线服务 `inference.models.add_custom`：添加自定义模型（下载或本地导入）。"""
    raise NotImplementedError


@service
def local_chat_models() -> list[LLMModel]:
    """总线服务 `inference.models.local_chat_models`：本地已登记的 chat 模型投影。"""
    raise NotImplementedError


@service
def recommended() -> list[JsonObject]:
    """总线服务 `inference.models.recommended`：推荐清单（含元信息）。"""
    raise NotImplementedError


__all__ = [
    "add",
    "add_custom",
    "local_chat_models",
    "recommended",
]
