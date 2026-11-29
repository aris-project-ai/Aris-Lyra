"""core 的可调参数（`audit.toml` / `notify.toml`）。

`core` 是常驻基础设施，`load_all()` 只 import 这里拿配置类。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..infra.toml import load_config


@dataclass
class AuditConfig:
    """审计可调参数（data/config/audit.toml）。"""

    max_records: int = 2000
    recent_default_limit: int = 50


@dataclass
class NotifyConfig:
    """桌面通知可调参数（data/config/notify.toml）。"""

    timeout_seconds: float = 5.0


_core_configs = None


def get_audit_config() -> AuditConfig:
    """加载审计配置。"""
    return load_config(AuditConfig(), "audit.toml")


def get_notify_config() -> NotifyConfig:
    """加载通知配置。"""
    return load_config(NotifyConfig(), "notify.toml")
