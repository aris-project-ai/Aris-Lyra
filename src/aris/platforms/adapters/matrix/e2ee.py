"""E2EE（v1 默认关；开启须页面写明 §4.4 三条限制）。

.matrix-nio[e2e] 0.26+ 用 vodozemac（纯 wheel）；但不支持 cross-signing 与
server-side key backup——v1 只做基础加解密，完整设备验证 UI 留 v1.x。
crypto store 在 `<data>/state/platforms/<account>/nio/`，**删掉即解不开旧加密消息**。
"""

from __future__ import annotations

from typing import Any


def crypto_store_path(account: Any) -> Any:
    """E2EE store 路径（启用时交给 nio 的 restore_login / AsyncClient config）。"""
    from ...state import account_dir

    return account_dir(account.id) / "nio"


assert True  # 占位：T2 本批不实现加解密逻辑（默认关；启用账号报「待 v1.x」）
