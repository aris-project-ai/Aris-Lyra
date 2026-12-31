"""skills 模块配置：zip 导入限额（`<data>/config/skills.toml [import]`）。"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from ...infra.toml import config_path


@dataclass(frozen=True)
class ImportLimits:
    """解压后限额（防 zip bomb）。"""

    max_total_mb: int = 10
    max_entries: int = 500
    max_file_mb: int = 2


def load_import_limits() -> ImportLimits:
    """读 [import] 表；文件缺失 / 解析失败 / 非法值回落到代码默认并记 warning。"""
    path = config_path("skills.toml")
    if path is None or not Path(path).is_file():
        return ImportLimits()
    try:
        with Path(path).open("rb") as f:
            data = tomllib.load(f)
    except (tomllib.TOMLDecodeError, OSError) as exc:
        logger.warning(f"skills.toml 读取失败，使用默认限额：{exc}")
        return ImportLimits()
    raw = data.get("import")
    if not isinstance(raw, dict):
        return ImportLimits()
    limits: dict[str, int] = {}
    for name in ("max_total_mb", "max_entries", "max_file_mb"):
        value = raw.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            limits[name] = value
        elif value is not None:
            logger.warning(f"skills.toml [import].{name} 非法，忽略")
    return ImportLimits(**limits)


__all__ = ["ImportLimits", "load_import_limits"]
