"""平台契约：适配器与 manager 之间的唯一语言（§4.4）。

`nio` 等协议类型不得越出 `adapters/<name>/`；出包一律转成本模块类型。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class ChatRef:
    """一个聊天（房间 / 会话）的平台无关引用。

    内部路由与去重只认 `chat_id`（room_id 等 opaque id）；别名由平台层维护，
    不进上下文（§4.4「单会话与上下文」）。
    """

    account: str  # 账号 id（platforms.toml 的 [[accounts]].id）
    chat_id: str  # 平台原始 opaque id（Matrix: room_id）
    chat_type: str  # "group" | "private"
    display_name: str = ""  # 人类可读名（段头用；运行时自动名或用户手填）


@dataclass(frozen=True)
class Inbound:
    """一条入站消息（适配器产出 → `chat.submit` 消费）。"""

    account: str
    chat: ChatRef
    sender: str  # 平台原始发送者 id（@user:server）
    sender_name: str  # 可读名（displayname，段头用）
    text: str  # 纯文本（含媒体占位展开后的正文）
    event_id: str  # 平台事件 id（去重键）
    occurred_at: Any = None  # 事件时间（UTC datetime；Matrix: origin_server_ts）
    image_path: str | None = None  # 落盘后的图片路径（S6 内容块；None = 纯文本）
    is_mention: bool = False  # @ 了机器人（门控 mention / direct 档用）
    is_reply_to_bot: bool = False  # 回复机器人的消息（only_trigger 判定）
    raw: dict[str, Any] = field(default_factory=dict)  # 原事件（审计用；不进上下文）


@dataclass(frozen=True)
class Outbound:
    """一条待发送消息（send_message 工具 / 出站队列载荷）。"""

    account: str
    chat_id: str
    text: str = ""
    reply_to_event_id: str | None = None  # quote
    mention_user_ids: list[str] = field(default_factory=list)  # @
    txn_id: str = ""  # 客户端生成幂等键；空 = 适配器生成


@dataclass(frozen=True)
class SendResult:
    """发送结果（成功 / 业务失败 / 结果未知——超时）。"""

    ok: bool
    event_id: str = ""  # 平台返回的事件 id
    error: str | None = None
    unknown: bool = False  # True = 结果未知（超时），模型不应重试


@runtime_checkable
class Adapter(Protocol):
    """协议适配器：manager 持有，每账号一个实例。"""

    def login(self) -> None:
        """登录 / 恢复会话（密码或 token）。"""
        ...

    def start_sync(self) -> None:
        """启动 /sync 循环（owner 线程 asyncio）。"""
        ...

    def stop_sync(self, timeout_s: float = 10.0) -> None:
        """协作式停止；超时强制取消。"""
        ...

    def send(self, outbound: Outbound) -> SendResult:
        """发送一条消息（串行按房间排队在 manager 侧保证）。"""
        ...


__all__ = ["Adapter", "ChatRef", "Inbound", "Outbound", "SendResult"]
