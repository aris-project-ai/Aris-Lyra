"""LLM 错误分类与处理。

把底层异常（SDK / httpx / 超时）归一化成统一的 LLMError 层级，
供 fallback 逻辑判断「是否切下家」、错误处理逻辑决定「怎么提示」。
"""

from __future__ import annotations

from typing import Any


class LLMError(Exception):
    """LLM 调用统一错误基类。"""

    def __init__(self, message: str, *, provider_id: str = "", detail: Any = None):
        super().__init__(message)
        self.provider_id = provider_id
        self.detail = detail


class LLMTimeoutError(LLMError):
    """请求超时（含总体超时预算耗尽）。"""


class AuthError(LLMError):
    """鉴权失败（401 / key 缺失）。"""


class RateLimitError(LLMError):
    """限流（429）。"""


class QuotaError(LLMError):
    """额度不足（403）。"""


class ServerError(LLMError):
    """提供方服务端错误（5xx）。"""


class NetworkError(LLMError):
    """网络层错误（连接失败、DNS 等）。"""


class ContextOverflowError(LLMError):
    """请求超出模型上下文上限（提供方以 400 / 413 拒绝）。

    这不是提供方故障，而是「请求太大」：不切换下家、不发报错文案、不广播提醒，
    交给上层压缩上下文后重试（MEMORY §8 第三手）。
    """


class NoCandidateError(LLMError):
    """没有提供方支持请求的模型。"""


class StoreStartupError(RuntimeError):
    """S10.6 lazy：首次使用触发的 PostgreSQL 后台启动失败（归报错文案四态）。"""


_RETRYABLE = (RateLimitError, ServerError, NetworkError, LLMTimeoutError)
"""可切换下家的错误类型。AuthError / QuotaError 属于配置问题，
切下家通常也没用，但仍走 fallback 尝试顺序。"""


def is_retryable(error: LLMError) -> bool:
    """该错误是否值得切换下家重试。"""
    return isinstance(error, _RETRYABLE)


# 提供方拒绝超长时的报错特征（各协议措辞不同，统一小写子串匹配）
_OVERFLOW_HINTS = (
    "context_length_exceeded",
    "context length",
    "maximum context",
    "too many tokens",
    "prompt is too long",
    "input is too long",
    "exceeds the model",
    "request too large",
    "reduce the length",
)


def looks_like_overflow(detail: Any) -> bool:
    """报错详情是否像「上下文超长」（400 也可能只是参数错，必须看内容）。"""
    text = str(detail or "").lower()
    return any(hint in text for hint in _OVERFLOW_HINTS)


def classify_http_status(status: int, provider_id: str = "", detail: Any = None) -> LLMError:
    """按 HTTP 状态码归类错误（400 / 413 再看是否超长）。"""
    if status in (400, 413) and looks_like_overflow(detail):
        return ContextOverflowError(
            f"请求超出上下文上限 (HTTP {status})", provider_id=provider_id, detail=detail
        )
    if status == 401:
        return AuthError(
            f"鉴权失败 (HTTP {status})，请检查 API key", provider_id=provider_id, detail=detail
        )
    if status == 429:
        return RateLimitError(f"请求受限 (HTTP {status})", provider_id=provider_id, detail=detail)
    if status == 403:
        return QuotaError(f"额度或权限不足 (HTTP {status})", provider_id=provider_id, detail=detail)
    if status >= 500:
        return ServerError(
            f"提供方服务端错误 (HTTP {status})", provider_id=provider_id, detail=detail
        )
    return LLMError(f"请求失败 (HTTP {status})", provider_id=provider_id, detail=detail)
