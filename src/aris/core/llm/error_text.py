"""报错文案四态（§4.27⑬）：本轮无法完成时发给用户的一句话。

四态：
- off：不出现；
- raw：原始报错，但抹掉 key / 路径 / traceback / 响应体（不绕过安全、不泄漏密钥）；
- auto：映射摘要（超时 / 鉴权 / 网络不可达 / 配额 / 未知），不带敏感信息；
- custom：角色级 error_text > 全局 llm_error_text。

文案按 locale 收在 locales/<locale>/llm.json 与配置里，业务逻辑不硬编码；
单轮最多一条由 engine 保证（已发首字占位就不再补报错文案）。
"""

from __future__ import annotations

import re

from aris.i18n import t

from .errors import (
    AuthError,
    LLMTimeoutError,
    NetworkError,
    QuotaError,
    RateLimitError,
    StoreStartupError,
)

ERROR_MODES: tuple[str, ...] = ("off", "raw", "auto", "custom")

# raw 态截断：原始报错只留一句，长响应体不往用户面前倒
RAW_MAX_CHARS = 300

# raw 态脱敏：密钥 / 路径 / 调用栈 / 响应体一律抹掉（安全优先，宁可少给信息）
_SANITIZERS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Bearer 必须放在通用 key 规则之前，否则先吃掉 "Bearer" 会留下后面的 token
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]+"), "Bearer [已隐藏]"),
    (re.compile(r"(?i)(authorization|api[_-]?key|token)\s*[:=]\s*\S+"), r"\1=[已隐藏]"),
    (re.compile(r"sk-[A-Za-z0-9_\-]{6,}"), "[已隐藏]"),
    (re.compile(r"(?<![\w./])/(?:[\w.\-]+/){1,}[\w.\-]*"), "[路径]"),
    (re.compile(r"\b[A-Za-z]:\\[^\s]+"), "[路径]"),
    (re.compile(r"(?si)traceback \(most recent call last\):.*"), "[调用栈已省略]"),
    (re.compile(r'(?m)^\s*File "[^"]+", line \d+.*$'), "[调用栈已省略]"),
    (re.compile(r"(?si)(response body|响应体)\s*[:=].*"), r"\1: [响应体已省略]"),
)


def sanitize_raw_error(error: BaseException) -> str:
    """raw 态：原始报错脱敏后原样发出（不映射、不改写语义）。"""
    text = str(error).strip() or error.__class__.__name__
    for pattern, replacement in _SANITIZERS:
        text = pattern.sub(replacement, text)
    text = " ".join(text.split())  # 折成一行，避免多行 traceback 刷屏
    if len(text) > RAW_MAX_CHARS:
        text = text[: RAW_MAX_CHARS - 1] + "…"
    return text


def auto_error_summary(error: BaseException) -> str:
    """auto 态：把错误归成五类摘要（超时 / 鉴权 / 网络 / 配额 / 未知），不带敏感信息。"""
    if isinstance(error, AuthError):
        code = "auth"
    elif isinstance(error, (QuotaError, RateLimitError)):
        code = "quota"
    elif isinstance(error, NetworkError):
        code = "network"
    elif isinstance(error, LLMTimeoutError):
        code = "timeout"
    elif isinstance(error, StoreStartupError):
        code = "store_startup"
    else:
        code = "unknown"
    return t("llm.error.auto." + code)


def format_llm_error(
    mode: str,
    error: BaseException | None,
    *,
    global_text: str,
    role_text: str | None = None,
) -> str:
    """按四态产出一句用户可见文案；返回空串表示不出现。

    参数:
        mode: off / raw / auto / custom（未知值按 custom 兜底）。
        error: 本轮失败的错误；raw / auto 用它，None 时退回 custom / 未知摘要。
        global_text: settings.llm_error_text（custom 的全局文案）。
        role_text: 角色级 character.toml 的 error_text（非空时优先于全局）。
    """
    normalized = (mode or "custom").strip().lower()
    if normalized not in ERROR_MODES:
        normalized = "custom"
    if normalized == "off":
        return ""
    if normalized == "raw":
        return sanitize_raw_error(error) if error is not None else global_text
    if normalized == "auto":
        return auto_error_summary(error) if error is not None else t("llm.error.auto.unknown")
    return (role_text or "").strip() or global_text


__all__ = [
    "ERROR_MODES",
    "RAW_MAX_CHARS",
    "auto_error_summary",
    "format_llm_error",
    "sanitize_raw_error",
]
