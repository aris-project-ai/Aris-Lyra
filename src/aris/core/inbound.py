"""入站消息载荷（chat.submit 契约类型；§4.4）。

放 core 的理由：它是跨模块总线载荷——platforms 产出、chat 消费，双方都不该
import 对方（CMCB 边界）；同 core/tools.py 的 ToolSpec 先例。
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field


@dataclass
class InboundMessage:
    """一条入站消息（chat.submit 载荷；§4.4 入参契约）。"""

    cid: str
    platform: str
    account_id: str
    chat_id: str
    chat_type: str  # group | private | frontend
    chat_label: str
    sender_id: str
    sender_label: str
    event_id: str
    text: str  # 文本真值（blocks 只装资源索引，§8.2）
    blocks: list[dict] = field(default_factory=list)
    occurred_at: datetime.datetime = field(default_factory=datetime.datetime.now)
    trigger: str = "direct"  # direct / mention / slash / probability / decision / autorun
    # 独立来源标记（"autorun"）；不伪装用户消息，供审计与 UI 区分
    source: str = ""
    session_id: str | None = None  # 显式绑定（WebUI 重试 / 脚本）；失配 → session_stale

    def source_key(self, scope: str) -> str:
        """缓冲键：per_chat = 平台+聊天；session = 整会话一份。"""
        if scope == "session":
            return "session"
        return self.platform + "/" + self.chat_id

    def preview(self, limit: int) -> str:
        """溢出预览：截到 limit 字符。"""
        text = (self.text or "").strip()
        if len(text) <= limit:
            return text
        return text[:limit] + "…"

    def token_estimate(self) -> int:
        """粗估 token：CJK 约 1 字 / token，ASCII 约 4 字符 / token（§4.4 口径）。"""
        cjk = sum(1 for ch in self.text if ord(ch) > 0x2E7F)
        return cjk + (len(self.text) - cjk) // 4 + 1


__all__ = ["InboundMessage"]
