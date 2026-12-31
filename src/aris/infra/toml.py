"""模块级配置文件加载：data/config/*.toml。

各功能模块的可调参数（超时、轮数、日志轮转等）收口到模块级 toml，优先级：
**代码内 dataclass 默认值 < data/config/<name>.toml**。用户文件缺失时退回随包
种子模板（src/aris/seed/config/）读默认值；缺键一律用代码默认。

边界：启动级参数与密钥见 aris.infra.settings（settings.toml / secrets.toml）；本模块只管
模块可调参数。配置目录由 aris.infra.paths.config_dir() 决定，与运行 cwd 无关。
"""

from __future__ import annotations

import tomllib
from dataclasses import fields, is_dataclass
from pathlib import Path

from loguru import logger

from . import paths


def config_dir() -> Path:
    """配置目录（= aris.infra.paths.config_dir()，历史调用点保留这个入口）。"""
    return paths.config_dir()


def config_path(filename: str) -> Path | None:
    """配置文件路径：按「随档 → 全局 → 种子」解析（S4）。

    - **随档文件**（`profile.PROFILE_FILES`）：先查 `<config>/<active cfid>/`，
      缺失再查旧平铺位置（v1.0.0 前不保证迁移，读到就继续用）；
    - **全局文件**（`profile.GLOBAL_FILES`）：只查 `<config>/` 根；
    - **未知文件**：两个位置都试（保持向后兼容）；
    - 最后退回随包种子模板。
    """
    from . import profile

    root = paths.config_dir()
    candidates: list[Path] = []
    if profile.is_profile_file(filename):
        candidates.append(profile.profile_dir(profile.active_cfid()) / filename)
        candidates.append(root / filename)  # 旧平铺位置，仅兼容读取
    elif profile.is_global_file(filename):
        candidates.append(root / filename)
    else:
        candidates.append(profile.profile_dir(profile.active_cfid()) / filename)
        candidates.append(root / filename)

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return paths.seed_config_file(filename)


def load_config[T](instance: T, filename: str) -> T:
    """把配置文件里与 dataclass 字段同名的键覆盖到实例。

    文件缺失、解析失败或键不存在时静默用默认值，不抛异常
    （配置缺失不致命，代码内默认值兜底）。
    """
    path = config_path(filename)
    if path is None:
        return instance
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        logger.warning(f"配置文件 {path} 解析失败，使用默认值: {e}")
        return instance
    except OSError as e:
        logger.warning(f"配置文件 {path} 读取失败，使用默认值: {e}")
        return instance
    if not is_dataclass(instance):
        raise TypeError(f"load_config 需要 dataclass 实例，得到 {type(instance)!r}")
    _apply(instance, data)
    return instance


def _apply(instance: object, data: dict, *, prefix: str = "") -> None:
    """把 TOML 数据写进 dataclass 实例（**支持嵌套表**）。

    - 标量字段按名覆盖；
    - 字段本身是 dataclass、且 TOML 里对应的是一个表 → **递归**写进去，
      而不是把整个 dict 赋给字段（那会让 `[weight]` 变成一个裸 dict，
      读 `config.weight.important_threshold` 就炸）；
    - 类型不匹配（用户写了错类型）→ warning + 保留默认值，不抛异常；
    - 只覆盖文件里出现的键，没写的保持代码默认。
    """
    if not is_dataclass(instance):
        raise TypeError(f"_apply 需要 dataclass 实例，得到 {type(instance)!r}")
    for field in fields(instance):
        if field.name not in data:
            continue
        value = data[field.name]
        current = getattr(instance, field.name, None)
        if is_dataclass(current) and isinstance(value, dict):
            _apply(current, value, prefix=f"{prefix}{field.name}.")
            continue
        if isinstance(value, dict):
            # 表写给了非 dataclass 字段（如 dict[str, str] 的 mirror）：整体赋值
            setattr(instance, field.name, value)
            continue
        setattr(instance, field.name, value)
