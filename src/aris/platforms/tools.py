"""send_message 工具（§4.4 发送工具，2026-11-11/12-03 定）：平台回复的唯一出口。

- **自主性硬原则**：白名单内完全自主（它是赛博生命体，不是「主人授权才开口」的助手）；
- 拒答 = 不调用；多发几条 = 多次调用；模型分段 = 每轮 3 条护栏内；
- 参数：target + text + quote。**描述里写 target 必填**（引导模型每次都给），
  **实现上省略 target 时向上回溯最近若干轮带显式 target 的调用**（`SendGate`），
  都没有才回落本轮来源；
- **quote=true 用本轮触发消息**：event_id 来自 ToolContext.trigger，不从历史反查；
- 别名解析失败返回错误并列候选；每轮最多 3 条、同一目标 1 秒 1 条（工程护栏）；
- 护栏状态由 `SendGate` 持有，**用 ToolContext.turn_id 判换轮并自动重置**；
- 历史追加 assistant 条目；跨目标标 `[→ Matrix·B ] 正文`；跨目标发送记审计。
"""

from __future__ import annotations

import time
from typing import Any

from loguru import logger

from aris.core.tools import ToolContext, ToolResult, ToolSpec

# 每轮护栏：最多 3 条；同一目标 1 秒 1 条
MAX_SENDS_PER_TURN = 3
SAME_TARGET_INTERVAL_S = 1.0
# 回溯深度：省略 target 时往回找最近 N 轮带显式 target 的调用（§4.4 2026-12-07 定）
DEFAULT_LOOKBACK_TURNS = 20


class SendGate:
    """发送护栏状态：**按轮自动重置**，并记住最近用过的显式 target。

    `turn_id` 来自 ToolContext（= 批次 id）。工具每次执行先比对：turn_id 变了就
    清空本轮计数与 last_target（但**保留 recent_targets**，供跨轮回溯）。

    为什么不用时间戳判轮：时钟可能回拨、单轮可能很长；批次 id 是天然幂等键。
    """

    def __init__(self, lookback_turns: int = DEFAULT_LOOKBACK_TURNS) -> None:
        self.count = 0
        self.last_target: str | None = None  # 本轮上一次发送目标（别名）
        self.last_sent_at = 0.0
        self.turn_id: str | None = None
        self.recent_targets: list[str] = []  # 最近显式 target（新的在前），跨轮保留
        self.lookback_turns = lookback_turns

    def reset(self, turn_id: str | None) -> None:
        """新轮开始：计数清零；**不丢 recent_targets**。"""
        self.count = 0
        self.last_target = None
        self.turn_id = turn_id

    def sync_turn(self, turn_id: str | None) -> None:
        """工具执行入口调用：turn_id 变了就重置本轮状态。"""
        if turn_id != self.turn_id:
            self.reset(turn_id)

    def remember(self, alias: str) -> None:
        """记一个显式 target（新的在前，去重，限长）。"""
        if alias in self.recent_targets:
            self.recent_targets.remove(alias)
        self.recent_targets.insert(0, alias)
        del self.recent_targets[self.lookback_turns :]

    def fallback_target(self) -> str | None:
        """省略 target 时的回溯：本轮上次 → 最近显式 target（上上…次）。"""
        if self.last_target:
            return self.last_target
        return self.recent_targets[0] if self.recent_targets else None


def build_tool_spec(
    *,
    manager: Any,
    gate: SendGate,
    book: Any,
    account_id: str,
    cid: str,
) -> ToolSpec:
    """构造 send_message 的 ToolSpec（enable 与否由 manager 决定）。

    本轮来源 / 触发消息 id 全部从 `ToolContext` 拿（loop 注入），
    因此本函数**不需要**在装配时就知道「谁触发了这一轮」。
    """

    def _fn(
        text: str = "",
        target: str = "",
        quote: bool = False,
        _context: ToolContext | None = None,
    ) -> ToolResult:
        ctx = _context or ToolContext()
        gate.sync_turn(ctx.turn_id)

        # 护栏 1：每轮条数
        if gate.count >= MAX_SENDS_PER_TURN:
            return ToolResult(ok=False, content="[本轮回复条数已达上限]", error_code="tool_error")
        if not (text or "").strip():
            return ToolResult(ok=False, content="[text 不能为空]", error_code="bad_arguments")

        trigger = ctx.trigger or {}
        source_alias = str(trigger.get("alias") or "") or None

        # 目标解析：显式 > 本轮上次 > 最近显式 target（上上…次）> 本轮来源
        explicit = (target or "").strip()
        wanted = explicit or gate.fallback_target() or source_alias
        if not wanted:
            return ToolResult(
                ok=False,
                content="[无可用发送目标：本轮无来源且未指定 target]",
                error_code="bad_arguments",
            )
        active_book = manager.book_for(ctx.cid) if hasattr(manager, "book_for") else None
        target_book = active_book or book
        entry = target_book.resolve(wanted)
        if entry is None:
            candidates = "、".join(target_book.candidates())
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

        # quote：只引用触发本轮的那条消息（无明确触发则忽略该参数）
        reply_to = str(trigger.get("event_id") or "") if quote else ""
        result = manager.send(
            entry.alias,
            text,
            account_id=entry.account,
            chat_id=entry.chat_id,
            reply_to=reply_to or None,
        )
        if not result.get("ok"):
            unknown = result.get("unknown")
            msg = "[发送失败：" + str(result.get("error", "?")) + "]"
            if unknown:
                msg = "[发送超时，结果未知——不要重试同一条消息]"
            return ToolResult(ok=False, content=msg, error_code="tool_error")

        # 成功：护栏记账 + 显式 target 进回溯表
        gate.count += 1
        gate.last_target = entry.alias
        gate.last_sent_at = now
        if explicit:
            gate.remember(entry.alias)
        if entry.alias != (source_alias or ""):
            logger.info(f"[跨目标发送] {entry.alias} ← {cid}（{len(text)} 字）")  # 审计：只观察

        return ToolResult(ok=True, content="已发送至 " + entry.alias)

    return ToolSpec(
        name="send_message",
        description=(
            "给白名单内的聊天发消息。**来自消息平台（微信 / Matrix 等）的入站消息，"
            "回复必须经本工具发出**；只输出纯文本不会送达对方（WebChat 展示完整流，不适用）。"
            "**target 必填**，用人类可读别名（如 微信·小明 / Matrix·摸鱼群）；"
            "若确实不知道别名可省略，系统按本轮来源回溯。"
            "quote=true = 引用触发你这条回复的那条消息。"
            "一条消息就是一次调用；要分成几条说就调用几次。"
            "不想回就不要调用本工具。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要发送的文本"},
                "target": {
                    "type": "string",
                    "description": "目标别名，如 Matrix·摸鱼群（必填）",
                },
                "quote": {"type": "boolean", "description": "是否引用触发消息（默认 false）"},
            },
            "required": ["text", "target"],
        },
        fn=_fn,
        owner="platforms",
        needs_context=True,  # 需要本轮 cid / turn_id / trigger
        read_only=False,  # 发消息算写操作（§3.9：默认串行、不做并行）
        concurrency_safe=False,
    )


__all__ = [
    "DEFAULT_LOOKBACK_TURNS",
    "MAX_SENDS_PER_TURN",
    "SAME_TARGET_INTERVAL_S",
    "SendGate",
    "build_tool_spec",
]
