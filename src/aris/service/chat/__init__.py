"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.chat.conf import ChatConfig
    from aris.chat.queue import InboundMessage
    from aris.chat.submit import SubmitResult

from aris.core.bus import event, service


@service
def control(cid: str, name: str, arg: str = "") -> SubmitResult:
    """控制项入口：平台层拦截 /# 命令后调用（§4.4「命令与控制项」）。"""
    raise NotImplementedError


@service
def control_reply(cid: str, name: str, arg: str = "") -> str | None:
    """通用 /# 控制动作直答：不进会话历史；未命中返回 None（剥前缀当普通消息）。"""
    raise NotImplementedError


@service
def drain() -> None:
    """chat.drain：停定时器并关闭全部管线（优雅停机；已封批条目留在队列）。"""
    raise NotImplementedError


@service
def submit(inbound: InboundMessage, *, config: ChatConfig | None = None) -> SubmitResult:
    """chat.submit：校验后入该 cid 管线；同步返回，不调模型（§4.4 入站契约）。"""
    raise NotImplementedError


@event
def turn_finished(cid: str | None, model_id: str, session_id: str) -> None:
    """一轮对话回复已落库后发布（memory 订阅做两周记 / 随机回忆判定）。"""
    raise NotImplementedError


__all__ = [
    "control",
    "control_reply",
    "drain",
    "submit",
    "turn_finished",
]
