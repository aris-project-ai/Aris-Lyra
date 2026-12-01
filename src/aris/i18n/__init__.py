"""轻量 i18n：扁平点号 key、命名空间懒加载、zh-CN 兜底。

v1 只做 CLI 的 zh-CN / en；WebUI 与配置项文案 v1 只有 zh-CN，
但仍全部走 `t()` / 资源，不硬编码。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from loguru import logger

LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"
DEFAULT_LOCALE = "zh-CN"
SUPPORTED_LOCALES = ("zh-CN", "en")
_ENV_KEYS = ("ARIS_LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")

_lock = threading.RLock()
_current: str | None = None
_catalogs: dict[tuple[str, str], dict[str, str]] = {}
_missing: set[str] = set()


def supported_locales() -> tuple[str, ...]:
    """当前支持的语言（v1：zh-CN / en）。"""
    return SUPPORTED_LOCALES


def _normalize(locale: str | None) -> str | None:
    """把外部语言名归一成本项目的 locale；不认识返回 None。"""
    if not locale:
        return None
    value = locale.strip()
    if not value:
        return None
    if value in SUPPORTED_LOCALES:
        return value
    lowered = value.lower()
    if lowered.startswith("zh"):
        return "zh-CN"
    if lowered.startswith("en"):
        return "en"
    return None


def _env_language() -> str | None:
    """按 ARIS_LANGUAGE > POSIX 顺序取第一个可识别语言。"""
    # settings.toml 的 [settings] language 会映射成 ARIS_LANGUAGE
    from ..infra.settings import ensure_config_loaded

    ensure_config_loaded()
    for key in _ENV_KEYS:
        raw = os.environ.get(key)
        if raw is None:
            continue
        raw = raw.strip()
        if not raw:
            continue
        if raw.lower() == "auto":
            continue
        normalized = _normalize(raw)
        if normalized is not None:
            return normalized
        logger.debug(f"忽略无法识别的语言设置 {key}={raw!r}，继续按 auto 探测")
    return None


def detect_locale() -> str:
    """探测语言：ARIS_LANGUAGE > LC_ALL > LC_MESSAGES > LANG > en。"""
    normalized = _env_language()
    if normalized is not None:
        return normalized
    return "en"


def set_locale(locale: str | None = None) -> str:
    """设置当前语言；None / auto 走 detect_locale。"""
    global _current
    normalized = _normalize(locale)
    if normalized is None:
        normalized = detect_locale()
    with _lock:
        _current = normalized
    return normalized


def current_locale() -> str:
    """当前语言（首次访问时探测并缓存）。"""
    global _current
    with _lock:
        if _current is None:
            _current = detect_locale()
        return _current


def _load_catalog(locale: str, namespace: str) -> dict[str, str]:
    """按需读 `locales/<locale>/<namespace>.json`（读失败按空目录处理）。"""
    cache_key = (locale, namespace)
    with _lock:
        cached = _catalogs.get(cache_key)
    if cached is not None:
        return cached

    path = LOCALES_DIR / locale / f"{namespace}.json"
    data: dict[str, str] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning(f"语言文件读取失败 {path}: {exc}")
            raw = {}
        if isinstance(raw, dict):
            # 资源文件 key 保留完整命名空间（cli.help.doctor），查表时整键比对
            data = {str(key): str(value) for key, value in raw.items()}
    with _lock:
        _catalogs[cache_key] = data
    return data


def _lookup(key: str) -> str | None:
    """按 key 查当前语言；缺时回退 zh-CN。"""
    namespace = key.partition(".")[0]
    if namespace == key:
        return None
    locale = current_locale()
    value = _load_catalog(locale, namespace).get(key)
    if value is not None:
        return value
    if locale != DEFAULT_LOCALE:
        value = _load_catalog(DEFAULT_LOCALE, namespace).get(key)
        if value is not None:
            logger.debug(f"语言 {locale} 缺 key {key}，回退 {DEFAULT_LOCALE}")
            return value
    return None


class _Params(dict[str, Any]):
    """缺参数时保留 `{name}` 占位并记 DEBUG，不让整句炸掉。"""

    def __missing__(self, key: str) -> str:
        logger.debug(f"语言插值缺参数 {key}")
        return "{" + key + "}"


def error_text(code: str, detail: str = "") -> str:
    """把错误码翻成一句人话；**缺 key 时回退到原始 detail**。

    为什么要回退：错误码是稳定契约，文案是展示层。翻译缺失时宁可显示技术原文，
    也不显示 `inference.err.xxx` 这种只有开发者看得懂的 key。
    """
    # 错误文案统一放 `cli.json`（CLI 与页面共用一份）；这里直读该目录，
    # 不走 `_lookup` 的「首段=namespace」规则——`inference.err.*` 的 namespace
    # 会是 `inference`，而资源文件名是 `cli`，两者对不上。
    key = f"inference.err.{code}"
    locale = current_locale()
    text = _load_catalog(locale, "cli").get(key)
    if text is None and locale != DEFAULT_LOCALE:
        text = _load_catalog(DEFAULT_LOCALE, "cli").get(key)
    if text is None:
        return detail or code
    return text


def t(key: str, **params: Any) -> str:
    """取当前语言的文案；缺失回退 zh-CN，再缺返回 key 本身。"""
    text = _lookup(key)
    if text is None:
        with _lock:
            if key not in _missing:
                _missing.add(key)
                logger.debug(f"缺失语言 key：{key}")
        return key
    if not params:
        return text
    try:
        return text.format_map(_Params(params))
    except (KeyError, ValueError) as exc:
        logger.debug(f"语言插值失败 {key}: {exc}")
        return text


__all__ = [
    "DEFAULT_LOCALE",
    "LOCALES_DIR",
    "SUPPORTED_LOCALES",
    "current_locale",
    "detect_locale",
    "error_text",
    "set_locale",
    "supported_locales",
    "t",
]
