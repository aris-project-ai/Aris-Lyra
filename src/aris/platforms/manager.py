"""账号生命周期管理（T3 充实）：状态机 / 退避 / 出站队列 / 部分启动。"""

from __future__ import annotations

from typing import Any


class SyncFailure(Exception):
    """同步失败三分类：retryable（退避重连）/ reauth（需重登）/ fatal（停止该账号）。"""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.account_message = message


class PlatformsManager:
    """持有全部账号的运行时（T2/T3 充实）；对外同步服务面。"""

    def start(self, only: list[str] | None = None) -> Any:
        """启动全部启用账号（按声明顺序；单账号失败不阻塞后续）。"""
        return None

    def stop(self) -> Any:
        """优雅停机（先停入站再 flush 出站；PG 不停）。"""
        return None

    def status(self) -> list[dict]:
        """各账号状态（WebUI 卡片 / aris status 聚合）。"""
        return []

    def send(self, target: str, text: str, **kwargs: Any) -> Any:
        """别名 → 解析 → 发送（T4/T6 接线）。"""
        raise NotImplementedError("T4/T6 接线")


__all__ = ["PlatformsManager"]
