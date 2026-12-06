"""send_message 工具（§4.4 发送工具，2026-11-11/12-03 定）：平台回复的唯一出口。

- **自主性硬原则**：白名单内完全自主（它是赛博生命体，不是「主人授权才开口」的助手）；
- 拒答 = 不调用；多发几条 = 多次调用；模型分段 = 每轮 3 条护栏内；
- 参数：target（人类可读别名）+ text + quote（布尔）；省略 target = 沿用本轮上次发送目标，
  本轮还没发过 = 本轮来源；quote=true = 引用触发本轮的消息（合批取 direct/mention 触发源）；
- 别名解析失败返回错误并列候选；每轮最多 3 条、同一目标 1 秒 1 条（工程护栏）；
- 历史追加 assistant 条目；跨目标标 `[→ Matrix·B ] 正文`；跨目标发送记审计。
"""

from __future__ import annotations

import time
from typing import Any

from loguru import logger

from aris.core.tools import ToolResult, ToolSpec

# 每轮护栏：最多 3 条；同一目标 1 秒 1 条
MAX_SENDS_PER_TURN = 3
SAME_TARGET_INTERVAL_S = 1.0


class SendGate:
    """一轮对话的发送护栏状态（每轮重置；由 chat 层轮次驱动）。"""

    def __init__(self) -> None:
        self.count = 0
        self.last_target: str | None = None  # 本轮上一次发送目标（别名）
        self.last_sent_at = 0.0
        self.trigger_source: str | None = None  # 本轮触发来源（别名；quote 用）

    def reset(self, trigger_source: str | None) -> None:
        """新轮开始：计数清零、触发来源更新。"""
        self.count = 0
        self.trigger_source = trigger_source


def build_tool_spec(
    *,
    manager: Any,
    gate: SendGate,
    book: Any,
    account_id: str,
    source_target: str | None,  # 本轮来源别名（省略 target 时回落）
    quote_event_id: str | None,  # 触发本轮的消息 id（quote=true 时引用）
    cid: str,
) -> ToolSpec:
    """构造 send_message 的 ToolSpec（enable 与否由 manager 决定）。"""

    def _fn(target: str = "", text: str = "", quote: bool = False) -> ToolResult:
        # 护栏 1：每轮条数
        if gate.count >= MAX_SENDS_PER_TURN:
            return ToolResult(ok=False, content="[本轮回复条数已达上限]", error_code="tool_error")
        # 目标解析：省略 = 沿用上次 → 本轮来源
        wanted = (target or "").strip() or gate.last_target or source_target
        if not wanted:
            return ToolResult(
                ok=False,
                content="[无可用发送目标：本轮无来源且未指定 target]",
                error_code="bad_arguments",
            )
        entry = book.resolve(wanted)
        if entry is None:
            candidates = "、".join(book.candidates())
            return ToolResult(
                ok=False,
                content=f"[目标别名无法解析：{wanted}。可用别名：{candidates}]",
                error_code="bad_arguments",
            )
        # 护栏 2：同一目标 1 秒 1 条
        now = time.monotonic()
        if entry.alias == gate.last_target and now - gate.last_sent_at < SAME_TARGET_INTERVAL_S:
            return ToolResult(
                ok=False, content="[同一目标发送过快，请稍后再发]", error_code="tool_error"
            )
        # quote：引用触发本轮的消息（无明确触发则忽略该参数）
        reply_to = quote_event_id if quote and quote_event_id else None
        # 发送（manager.send → 适配器；失败标 unknown 时模型不应重试）
        result = manager.send(
            wanted,
            text,
            account_id=entry.account,
            chat_id=entry.chat_id,
            reply_to=reply_to,
        )
        if not result.get("ok"):
            unknown = result.get("unknown")
            msg = "[发送失败：" + str(result.get("error", "?")) + "]"
            if unknown:
                msg = "[发送超时，结果未知——不要重试同一条消息]"
            return ToolResult(ok=False, content=msg, error_code="tool_error")
        # 成功：护栏记账 + 历史由 chat 层追加（assistant 条目）
        gate.count += 1
        gate.last_target = entry.alias
        gate.last_sent_at = now
        cross_target = entry.alias != (source_target or "")
        if cross_target:
            logger.info(f"[跨目标发送] {entry.alias} ← {cid}（{len(text)} 字）")  # 审计：只观察

        return ToolResult(ok=True, content="已发送至 " + entry.alias)

    return ToolSpec(
        name="send_message",
        description=(
            "给白名单内的聊天发消息。target 用人类可读别名（如 Matrix·摸鱼群）；"
            "给白名单内的聊天发消息。target 用人类可读别名（如 Matrix·摸鱼群）；"
            "省略 target = 回到本轮来源；quote=true = 引用触发你这条回复的消息。"
            "拒答就完全不调用本工具。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "目标别名；省略 = 本轮来源"},
                "text": {"type": "string", "description": "要发送的文本"},
                "quote": {"type": "boolean", "description": "是否引用触发消息（默认 false）"},
            },
            "required": ["text"],
        },
        fn=_fn,
        owner="platforms",
        needs_context=False,
        read_only=False,  # 发消息算写操作（§3.9：默认串行、不做并行）
        concurrency_safe=False,
        timeout_s=35,  # 覆盖全局 120？不——35 < 120 更紧；manager 内部 30s
        max_result_chars=None,
    )
