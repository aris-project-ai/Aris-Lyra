"""本地 chat 流式推理：经调度器租约 + worker client 消费 chat.start 流。

契约在 aris.service.inference.chat；本模块只做运行期实现，不注册服务。
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

from loguru import logger

from aris.core.connection.llm.adapters.base import StreamDelta
from aris.core.connection.llm.errors import LLMError

from .scheduler import BudgetExceeded, ModelBusy, ModelNotLoaded, scheduler


def chat_stream(
    model_id: str,
    messages: list[dict[str, Any]],
    *,
    thinking: str | None = None,
    budget_s: float | None = None,
) -> Iterator[StreamDelta]:
    """执行一次本地 chat 流式推理（模型未加载 / 排队满 / 预算不足即抛 LLMError）。

    加载由调度器负责（计入预算），请求经 worker 的 chat.start 发出；
    本地条目的 busy / 加载失败 / 预算不足都不可重试，由 LLMEngine 跳下一条。
    """
    try:
        lease = scheduler().lease(model_id, timeout_s=float(budget_s or 60.0))
    except (ModelNotLoaded, ModelBusy, BudgetExceeded) as exc:
        raise LLMError(str(exc)) from exc

    deadline = time.monotonic() + float(budget_s) if budget_s is not None else None
    params: dict[str, Any] = {}
    if thinking:
        params["thinking"] = thinking

    with lease as model:
        client = model.client
        message: dict[str, Any] = {"type": "chat.start", "messages": messages}
        if params:
            message["params"] = params
        try:
            for reply in client.stream(message, timeout_s=float(budget_s or 300.0)):
                if deadline is not None and time.monotonic() > deadline:
                    break
                kind = str(reply.get("type", ""))
                if kind == "chat.delta":
                    text = str(reply.get("text") or "")
                    if text:
                        if str(reply.get("kind", "content")) == "reasoning":
                            yield StreamDelta(reasoning=text)
                        else:
                            yield StreamDelta(content=text)
                elif kind == "chat.end":
                    yield StreamDelta(
                        finish_reason=str(reply.get("finish_reason") or "stop"),
                        usage=reply.get("usage"),
                    )
                    return
                elif kind == "chat.error":
                    raise LLMError(
                        str(reply.get("message") or reply.get("error") or "本地推理失败")
                    )
        except LLMError:
            raise
        except Exception as exc:
            logger.warning(f"本地推理 {model_id} 流中断：{exc}")
            raise LLMError(f"本地推理失败：{exc}") from exc
        raise LLMError("本地推理超出总预算")


__all__ = ["chat_stream"]
