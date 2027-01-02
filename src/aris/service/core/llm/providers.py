"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.connection.llm.config import ProviderConfig

from aris.core.bus import service


@service
def add(pid: str, name: str, base_url: str) -> bool:
    """添加新提供方；id 已存在或参数非法时返回 False 不写盘。"""
    raise NotImplementedError


@service
def check() -> list[tuple[str, str]]:
    """配置体检：返回 ``[(level, message)]``，level ∈ error / warning。"""
    raise NotImplementedError


@service
def delete(pid: str) -> list[str]:
    """删除提供方；被引用时拒绝并返回引用清单（§6），成功返回 []。"""
    raise NotImplementedError


@service
def load() -> ProviderConfig:
    """加载全部提供方配置（含 models 明细）。"""
    raise NotImplementedError


@service
def model_add(pid: str, model_id: str, model_name: str, context_length: int) -> bool:
    """给指定提供方添加模型；model id 全局重复或参数非法返回 False。"""
    raise NotImplementedError


@service
def model_delete(pid: str, model_id: str) -> None:
    """从指定提供方删除模型（只动该提供方自己的 models 表）。"""
    raise NotImplementedError


__all__ = [
    "add",
    "check",
    "delete",
    "load",
    "model_add",
    "model_delete",
]
