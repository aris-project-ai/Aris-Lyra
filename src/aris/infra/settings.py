"""全局配置（启动级参数与密钥）。

两个来源，都落在 data/config/（路径见 aris.infra.paths），缺失时回落到随包种子模板：

- settings.toml：[settings] 表里的**非密钥**启动参数，键名映射成 ARIS_<KEY> 环境变量
  （例如 log_level → ARIS_LOG_LEVEL）；data_dir 不在这里配，只认进程环境
  ARIS_DATA_DIR（否则鸡生蛋：先要知道 data 在哪才能读配置）。
- secrets.toml：键名**就是**环境变量名（DEEPSEEK_API_KEY 等），只放密钥，
  首次播种时置 0600。

优先级：**进程环境变量 > TOML**。TOML 的值只 setdefault，不覆盖已存在的环境变量；
提供方的 api_key_env 直读 os.environ，靠这一步保持一致。
"""

from __future__ import annotations

import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Literal

from loguru import logger
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from . import paths


def _config_path(name: str) -> Path | None:
    """用户配置优先，缺失时用随包种子模板（S4 起支持配置档）。

    `settings.toml` 与 `secrets.toml` 的归属不同：前者随档、后者全局，
    统一走 `infra.toml.config_path()` 的解析顺序，避免两处规则打架。
    """
    from .toml import config_path

    return config_path(name)


def _read_toml(name: str) -> dict:
    path = _config_path(name)
    if path is None:
        return {}
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logger.warning(f"配置文件 {path} 读取失败，改用默认值: {exc}")
        return {}
    return data if isinstance(data, dict) else {}


def _load_config_into_environ() -> None:
    """把 TOML 配置注入 os.environ（仅 setdefault，不覆盖进程环境变量）。"""
    settings = _read_toml("settings.toml").get("settings", {})
    if isinstance(settings, dict):
        for key, value in settings.items():
            if not isinstance(key, str) or not key or key == "data_dir":
                continue
            os.environ.setdefault(f"ARIS_{key.upper()}", str(value))
    for key, value in _read_toml("secrets.toml").items():
        if isinstance(key, str) and key and value is not None and not isinstance(value, dict):
            os.environ.setdefault(key, str(value))


# ---------- 密钥：结构化读取（不注入环境变量） ----------

# 调试覆盖：`--secrets-overlay <path>` 指定的 TOML 会深合并到 secrets.toml 之上。
# 只存路径，不把密钥值放进环境变量或命令行。
_overlay_path: Path | None = None


def set_secrets_overlay(path: Path | None) -> None:
    """设置 / 清除调试用的密钥覆盖文件（清缓存，下一次读取即生效）。"""
    global _overlay_path
    _overlay_path = Path(path) if path is not None else None
    load_secrets.cache_clear()


def secrets_overlay() -> Path | None:
    """当前生效的覆盖文件路径（诊断 / 测试用）。"""
    return _overlay_path


def _merge_secrets(base: dict, extra: dict) -> dict:
    """递归合并：同名的表深合并，其余以 overlay 为准。"""
    merged = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_secrets(merged[key], value)
        else:
            merged[key] = value
    return merged


@lru_cache
def load_secrets() -> dict:
    """读 `secrets.toml`（全局配置，不随档），有 overlay 时合并。

    结构按「谁用」分组，例如 `[llm.deepseek] api_key = "..."`；
    不做大小写转换，也不把值写进环境变量。
    """
    data = _read_toml("secrets.toml")
    if _overlay_path is None:
        return data
    try:
        with _overlay_path.open("rb") as handle:
            overlay = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logger.warning(f"密钥覆盖文件读取失败（{_overlay_path}），只用 secrets.toml：{exc}")
        return data
    logger.info(f"密钥覆盖已启用：{_overlay_path}")
    return _merge_secrets(data, overlay)


def secret(*parts: str) -> str | None:
    """按路径取一个密钥值：`secret("llm", "deepseek", "api_key")`。

    任何一级缺失都返回 None（调用方自己决定是降级还是报错）；表节点不当值返回。
    """
    node: object = load_secrets()
    for part in parts:
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    if node is None or isinstance(node, dict | list):
        return None
    return str(node)


def has_secret(*parts: str) -> bool:
    """该密钥是否已配置（只回布尔，永不回显值）。"""
    return bool(secret(*parts))


def ensure_config_loaded() -> None:
    """确保 TOML 配置已注入 os.environ（幂等；给直接读 os.environ 的调用方用）。"""
    _load_config_into_environ()


def _default_data_dir() -> Path:
    return paths.data_root()


class Settings(BaseSettings):
    """Aris 全局配置（pydantic-settings，字段带 ARIS_ 前缀）。"""

    model_config = SettingsConfigDict(env_prefix="ARIS_", extra="ignore")

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    # 语言：auto（按 POSIX 探测）/ zh-CN / en；CLI 用户可见文案按它走 t()
    language: Literal["auto", "zh-CN", "en"] = "auto"
    data_dir: Path = Field(default_factory=_default_data_dir)

    # LLM 连接
    llm_providers_file: Path = Field(default_factory=lambda: paths.config_dir() / "providers.toml")
    llm_fallback_timeout: float = 30.0
    llm_first_token_stall: float = 3.0  # 首字占位：超过该秒数无产出先显示预设提示语
    # 报错文案（§4.27⑬）：本轮无法完成时发给用户的一句话；四态见 core/llm/error_text.py
    llm_error_mode: Literal["off", "raw", "auto", "custom"] = "custom"
    llm_error_text: str = "help"  # custom 态的文字；角色级 character.toml 的 error_text 优先


@lru_cache
def get_settings() -> Settings:
    """获取全局配置单例（首次调用时把 TOML 配置 setdefault 进 os.environ）。"""
    _load_config_into_environ()
    return Settings()
