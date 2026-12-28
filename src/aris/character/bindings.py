"""角色与平台实例的绑定视图(S10 §4.8,T16 定 A 方案)。

**唯一真相源是 `platforms.toml` 的 `[[accounts]].cid`**:一个账号只有一个 cid,
所以「一个平台实例只能给一个角色用」由结构保证,不靠双向校验维持。
角色侧不存镜像,需要时经总线 `platforms.accounts` 现算。

同一角色可以绑定多个平台实例(一个角色、多个入口),这是允许的方向。
"""

from __future__ import annotations

from typing import Any

from aris.core.bus.platforms import accounts as bus_platforms_accounts


def accounts_for(cid: str) -> list[dict[str, Any]]:
    """该角色绑定的平台账号(现算;platforms 模块缺席时为空)。"""
    if not bus_platforms_accounts.bound:
        return []
    return [
        dict(account)
        for account in bus_platforms_accounts() or []
        if str(account.get("cid") or "") == cid
    ]


def platform_ids_for(cid: str) -> list[str]:
    """该角色绑定的平台账号 id 列表(旧契约 `platform_ids` 的派生视图)。"""
    return [str(account.get("id")) for account in accounts_for(cid) if account.get("id")]


__all__ = ["accounts_for", "platform_ids_for"]
