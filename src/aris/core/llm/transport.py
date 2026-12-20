"""请求执行工具：把格式化好的请求体发给提供方并消费响应。

两种传输实现：
- sdk：openai 官方 SDK（默认，成熟省事，base_url 指向任意兼容端点）
- httpx：手写 HTTP 请求（零 SDK 依赖，便于调试与兜底）

两者都产出统一的流式增量事件 StreamDelta，供上层消费。
当前只支持 chat 格式；后续新增格式在对应函数里扩展。
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from typing import Any

import httpx
from loguru import logger

from .adapters.base import StreamDelta
from .config import DEFAULT_CONNECT_TIMEOUT, LLMProvider
from .errors import (
    AuthError,
    LLMError,
    LLMTimeoutError,
    NetworkError,
    RateLimitError,
    classify_http_status,
)
from .formatters import to_openai_chat_body
from .message import ChatRequest, ToolCall

# openai SDK 内建退避重试次数：瞬时断连容忍（sdk 默认 2），与 httpx 手写路径对齐
SDK_MAX_RETRIES = 0  # §4.2：SDK 内建重试关闭，重试只由 engine 负责

__all__ = ["StreamDelta", "stream_chat"]


def stream_chat(
    provider: LLMProvider, request: ChatRequest, timeout: float
) -> Iterator[StreamDelta]:
    """按 api_format 分发到协议适配器。"""
    from .adapters.base import get_adapter

    adapter = get_adapter(provider.api_format.value)
    yield from adapter.stream(provider, request, timeout)


def _sdk_timeout(total: float, connect: float) -> Any:
    """构造 openai SDK 可接受的超时对象。

    openai 3.x 的 HTTP 层是 httpx2，传 httpx.Timeout 会在类型检查里报错。
    优先用 httpx2；老版本 openai（httpx 时代）回退到 httpx。
    """
    try:
        import httpx2

        return httpx2.Timeout(total, connect=connect)
    except ImportError:
        return httpx.Timeout(total, connect=connect)


def _api_key(provider: LLMProvider) -> str:
    """从环境变量读取该提供方的 API key。

    若当前进程未注入（如被直接 import 使用而非走 CLI 入口），
    先把 data/config 的配置同步进 os.environ 再读取。
    """
    from aris.infra.settings import ensure_config_loaded

    ensure_config_loaded()
    if not provider.api_key_env:
        # 空 api_key_env = 该端点不需要鉴权（本地 Ollama / LM Studio / vLLM 等）。
        # 但 openai SDK 拒绝空串，给一个占位符：服务端不会校验它。
        return "not-needed"
    key = os.environ.get(provider.api_key_env)
    if not key:
        raise AuthError(
            f"未找到 API key，请在 data/config/secrets.toml 设置 {provider.api_key_env}",
            provider_id=provider.id,
        )
    return key


def _stream_openai_sdk(
    provider: LLMProvider, request: ChatRequest, timeout: float
) -> Iterator[StreamDelta]:
    """openai SDK 实现。"""
    try:
        from openai import OpenAI
    except ImportError as e:
        raise LLMError(f"openai SDK 未安装: {e}", provider_id=provider.id) from e

    _, mid = request.model_id.split("/", 1)  # 引用口径 provider/model
    model = provider.get_model(mid)
    if model is None:
        raise LLMError(
            f"提供方 {provider.id} 不支持模型 {request.model_id}", provider_id=provider.id
        )

    # 结构化超时：connect 单独设短，总超时/读超时沿用 provider.timeout。
    # openai 3.x 改用 httpx2 作为 HTTP 层，Timeout 必须来自 httpx2（httpx 1.x 的类型不兼容）。
    http_timeout = _sdk_timeout(timeout, DEFAULT_CONNECT_TIMEOUT)
    client = OpenAI(
        api_key=_api_key(provider),
        base_url=provider.base_url,
        timeout=http_timeout,
        max_retries=SDK_MAX_RETRIES,
    )
    body = to_openai_chat_body(request, model.request_name)
    # openai SDK 不认 thinking / reasoning_effort 等非标准参数，需放进 extra_body
    extra_body: dict = {}
    for extra_key in ("thinking", "reasoning_effort"):
        if extra_key in body:
            extra_body[extra_key] = body.pop(extra_key)

    try:
        stream = client.chat.completions.create(**body, extra_body=extra_body or None)
        calls: dict[int, dict] = {}  # index -> {id, name, arguments}
        finished = False
        for chunk in stream:
            # usage chunk 的 choices 为空,必须在这之前取(第一手:实测 token)
            usage = getattr(chunk, "usage", None)
            if usage is not None:
                yield StreamDelta(usage=_usage_dict(usage))
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            delta = choice.delta
            content = delta.content or ""
            reasoning = getattr(delta, "reasoning_content", None) or ""
            if content or reasoning:
                yield StreamDelta(content=content, reasoning=reasoning)
            if delta.tool_calls:
                # 工具参数分片，需按 index 累积拼接（`docs/process/v1/S7-llm-connection.md`）
                for tc in delta.tool_calls:
                    slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        slot["name"] = tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
            if choice.finish_reason and not finished:
                # 流结束：带完整 tool_calls + finish_reason 的完成事件。
                # 不 break:usage chunk 在 finish 之后,要继续读到流尾。
                finished = True
                yield StreamDelta(
                    finish_reason=choice.finish_reason, tool_calls=_finalize_calls(calls)
                )
                calls.clear()
    except Exception as e:
        raise _wrap_sdk_error(e, provider.id) from e


def _usage_dict(usage: object) -> dict[str, int]:
    """提供方的 usage(SDK 对象或 SSE dict)→ 统一字段。

    只收三个标准字段;各协议命名不同(Anthropic 是 input/output_tokens),
    由各适配器先映射成 prompt/completion。
    """

    def _get(key: str) -> object:
        if isinstance(usage, dict):
            return usage.get(key)
        return getattr(usage, key, None)

    out: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = _get(key)
        if isinstance(value, (int, float, str)):
            out[key] = int(value)
    if "total_tokens" not in out and out:
        out["total_tokens"] = out.get("prompt_tokens", 0) + out.get("completion_tokens", 0)
    return out


def _finalize_calls(calls: dict[int, dict]) -> list[ToolCall]:
    """把按 index 拼好的调用碎片转成完整 ToolCall（arguments 解析为 dict）。

    参数 JSON 解析失败时按空参数处理（不致命，避免一条坏 JSON 炸掉整轮）。
    """
    result: list[ToolCall] = []
    for index in sorted(calls):
        slot = calls[index]
        try:
            arguments = json.loads(slot["arguments"]) if slot["arguments"] else {}
        except json.JSONDecodeError:
            logger.warning(f"工具 {slot['name']} 参数 JSON 解析失败，按空参数处理")
            arguments = {}
        result.append(ToolCall(id=slot["id"], name=slot["name"], arguments=arguments))
    return result


def _stream_httpx(
    provider: LLMProvider, request: ChatRequest, timeout: float
) -> Iterator[StreamDelta]:
    """httpx 手写实现（SSE 解析）。"""
    _, mid = request.model_id.split("/", 1)  # 引用口径 provider/model
    model = provider.get_model(mid)
    if model is None:
        raise LLMError(
            f"提供方 {provider.id} 不支持模型 {request.model_id}", provider_id=provider.id
        )

    url = f"{provider.base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {_api_key(provider)}",
        "Content-Type": "application/json",
    }
    body = to_openai_chat_body(request, model.request_name)

    try:
        http_timeout = httpx.Timeout(timeout, connect=DEFAULT_CONNECT_TIMEOUT)
        with httpx.stream("POST", url, json=body, headers=headers, timeout=http_timeout) as resp:
            if resp.status_code >= 400:
                detail = resp.read().decode("utf-8", errors="replace")
                raise classify_http_status(resp.status_code, provider.id, detail)
            calls: dict[int, dict] = {}  # index -> {id, name, arguments}
            finish_reason: str | None = None
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    obj = json.loads(payload)
                except json.JSONDecodeError:
                    logger.debug(f"忽略无法解析的 SSE 行: {line}")
                    continue
                usage = obj.get("usage")
                if usage:
                    yield StreamDelta(usage=_usage_dict(usage))
                if not obj.get("choices"):
                    continue
                choice = obj["choices"][0]
                delta = choice.get("delta", {}) or {}
                content = delta.get("content") or ""
                reasoning = delta.get("reasoning_content") or ""
                if content or reasoning:
                    yield StreamDelta(content=content, reasoning=reasoning)
                for tc in delta.get("tool_calls") or []:
                    # 工具参数分片，需按 index 累积拼接
                    slot = calls.setdefault(
                        tc.get("index", 0), {"id": "", "name": "", "arguments": ""}
                    )
                    fn = tc.get("function") or {}
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    if fn.get("name"):
                        slot["name"] = fn["name"]
                    if fn.get("arguments"):
                        slot["arguments"] += fn["arguments"]
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
            if finish_reason:
                yield StreamDelta(finish_reason=finish_reason, tool_calls=_finalize_calls(calls))
    except LLMError:
        raise
    except httpx.TimeoutException as e:
        raise LLMTimeoutError(f"请求超时 ({timeout}s)", provider_id=provider.id) from e
    except httpx.HTTPError as e:
        raise NetworkError(f"网络错误: {e}", provider_id=provider.id) from e


def _wrap_sdk_error(e: Exception, provider_id: str) -> LLMError:
    """把 openai SDK 异常归一化成 LLMError 层级。"""
    from openai import APIStatusError, APITimeoutError
    from openai import AuthenticationError as SdkAuthError
    from openai import RateLimitError as SdkRateLimitError

    if isinstance(e, APITimeoutError):
        return LLMTimeoutError(f"请求超时: {e}", provider_id=provider_id)
    if isinstance(e, SdkAuthError):
        return AuthError(f"鉴权失败: {e}", provider_id=provider_id)
    if isinstance(e, SdkRateLimitError):
        return RateLimitError(f"请求受限: {e}", provider_id=provider_id)
    if isinstance(e, APIStatusError):
        return classify_http_status(e.status_code, provider_id, str(e))
    return LLMError(f"SDK 调用失败: {e}", provider_id=provider_id)
