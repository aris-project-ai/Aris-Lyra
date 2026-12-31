"""账号状态目录读写：`<data>/state/platforms/<account>/`（§4.4 状态落点）。

`matrix.json`（since / device_id / 最后同步时间 / 状态机）属**可重建层**：
写失败只记 warning、不阻断连接（§4.27 ⑤）。E2EE 的 nio/ store 同目录，
**删掉即解不开旧加密消息**（备份说明须写）。
"""

from __future__ import annotations

import json
from pathlib import Path

from loguru import logger

from aris.infra import paths


def account_dir(account: str) -> Path:
    """`<data>/state/platforms/<account>/`。"""
    return paths.state_dir() / "platforms" / account


def state_path(account: str, *, platform_type: str = "matrix") -> Path:
    """账号状态文件路径：按平台类型分文件（如 matrix.json / weixin_clawbot.json）。"""
    return account_dir(account) / f"{platform_type}.json"


def load_state(account: str, *, platform_type: str = "matrix") -> dict:
    """读账号状态文件（缺失 / 损坏 = 空字典，可重建层不致命）。"""
    path = state_path(account, platform_type=platform_type)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f"账号 {account} 状态文件损坏，按空处理：{e}")
        return {}


def save_state(account: str, patch: dict, *, platform_type: str = "matrix") -> None:
    """合并写账号状态（原子写；失败只 warning 不阻断）。"""
    data = load_state(account, platform_type=platform_type) | patch
    path = state_path(account, platform_type=platform_type)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        logger.warning(f"账号 {account} 状态写入失败（不阻断）：{e}")


__all__ = ["account_dir", "load_state", "save_state", "state_path"]
