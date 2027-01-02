"""上下文压缩(compact)的判定与提示词:chat 主导,记忆只消费结果。

契约:`MEMORY.md` §8,S10 §4.21。这里放**纯逻辑**(阈值判定、历史切分、摘要提示词),
编排(调抽取、发摘要请求、双写、重建 history)在 `ChatSession`。

三条硬口径:

- **实际阈值 = min(配置阈值, 上下文上限 − 最大输出预留)**,不得等于上下文上限;
- 摘要是**滚动合并**:输入含上一次摘要,新对话优先,旧摘要仍成立的保留;
- 尾部原文按**对话消息**计(`compact.toml` 的 `tail_messages`,0~20)。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..core.connection.llm.message import Message, MessageRole
from .compact_conf import CompactConfig, effective_threshold

# 摘要消息的固定开头(契约 §6.1 / §8:与 [记忆·…] 注入块同语义)
SUMMARY_PREFIX = "[记忆·对话摘要]"


@dataclass(frozen=True)
class CompactFailed(RuntimeError):
    """压缩未能完成(抽取或摘要失败、压缩后仍超长)。

    契约:整轮失败、不回复,原文保留,下一轮重试。
    """


@dataclass(frozen=True)
class CompactDecision:
    """一次阈值判定。"""

    should: bool
    threshold: int
    target: int
    reason: str


def decide(
    *,
    context_tokens: int,
    context_limit: int | None,
    config: CompactConfig,
    reserve: int,
) -> CompactDecision:
    """按两档 / 单档规则判断要不要压缩,并给出目标。

    - 上下文上限未知(模型元信息没有 `context_length`)→ 不压缩(不猜);
    - `context_tokens > 实际阈值` 才触发;
    - 目标:两档模式下超过 `large_context_threshold` 用 `large_context_target`,
      否则 `small_context_ratio × 当前`;单档用 `ratio × 当前`。
    """
    if not context_limit or context_limit <= 0:
        return CompactDecision(False, 0, context_tokens, "上下文上限未知")
    threshold = effective_threshold(config, context_limit=context_limit, max_output_reserve=reserve)
    if config.mode == "two_tier" and context_tokens > config.large_context_threshold:
        target = config.large_context_target
    else:
        ratio = config.small_context_ratio if config.mode == "two_tier" else config.ratio
        target = int(context_tokens * ratio)
    should = context_tokens > threshold
    reason = "超过阈值" if should else "未到阈值"
    return CompactDecision(should, threshold, max(1, target), reason)


def fallback_ratios() -> tuple[float, ...]:
    """提供方拒绝超长时的逐级回退比例(契约 §4.21)。"""
    return (0.85, 0.70, 0.50, 0.35)


@dataclass(frozen=True)
class SplitHistory:
    """历史切分结果:上次摘要 / 待压缩段 / 尾部原文,各自带时间戳与 seq。"""

    previous_summary: str | None
    segment: list[Message]
    segment_stamps: list[datetime | None]
    segment_seqs: list[int | None]
    tail: list[Message]
    tail_stamps: list[datetime | None]
    tail_seqs: list[int | None]


def split_history(
    history: list[Message],
    *,
    tail_messages: int,
    stamps: list[datetime | None] | None = None,
    seqs: list[int | None] | None = None,
) -> SplitHistory:
    """把历史切成(上次摘要, 待压缩段, 尾部原文)。

    `history[0]` 是 system,不参与压缩;已有的 `[记忆·对话摘要]` 消息单独取出
    作为上次摘要(它属于前情,不重复压缩),其余按尾部 N 条保留。
    """
    body = history[1:]
    body_stamps = (stamps or [None] * len(history))[1:]
    body_seqs = (seqs or [None] * len(history))[1:]
    previous: str | None = None
    kept: list[Message] = []
    kept_stamps: list[datetime | None] = []
    kept_seqs: list[int | None] = []
    for msg, stamp, seq in zip(body, body_stamps, body_seqs, strict=True):
        if (
            previous is None
            and msg.role is MessageRole.USER
            and (msg.content or "").startswith(SUMMARY_PREFIX)
        ):
            previous = (msg.content or "")[len(SUMMARY_PREFIX) :].strip()
            continue
        kept.append(msg)
        kept_stamps.append(stamp)
        kept_seqs.append(seq)
    tail_count = max(0, min(tail_messages, len(kept)))
    cut = len(kept) - tail_count
    return SplitHistory(
        previous_summary=previous,
        segment=kept[:cut],
        segment_stamps=kept_stamps[:cut],
        segment_seqs=kept_seqs[:cut],
        tail=kept[cut:],
        tail_stamps=kept_stamps[cut:],
        tail_seqs=kept_seqs[cut:],
    )


def summary_instruction(*, has_previous: bool) -> str:
    """摘要提示词(五节 + 合并要求;写法约束代替长度上限,契约 §4.21)。

    不给长度上限:撞到输出上限就接受并记 warning,截断的摘要也比砍掉整轮好。
    """
    merge = (
        """
## 合并要求
- 上面的 `[记忆·对话摘要]` 是你之前的摘要,只作前情,不要重复抽取;
- 新对话优先:旧摘要里仍然成立的内容保留,被新对话纠正、已经不再重要的删掉;
- 只返回合并后的正文,不要复述原文。
"""
        if has_previous
        else ""
    )
    return f"""下面是你需要整理的材料。请把它们写成一份给模型续聊用的结构化记录。

## 输出格式
用 Markdown，按以下小节输出；没有内容的小节写“（无）”。每节一行一条。

### 这段时间发生了什么
-

### 对方近况与状态
-

### 约定与承诺
-

### 关系与情绪变化
-

### 未完成的事
-

## 写法
- 用名字写「老张」「Aris」，不写「我 / 你 / 用户 / 对方」；
- 每条带绝对时间，格式 `2026-11-10 21:03`；
- 一行一条，短句；不写大段、不嵌套列表、不写前言；
- 只写事实与明确的情绪，不编造；不提及“压缩”“摘要过程”。
{merge}"""


def summary_request(
    system_prompt: str,
    segment: list[Message],
    *,
    previous_summary: str | None,
) -> list[Message]:
    """组装摘要请求:原样的段消息(保住缓存前缀)+ 末尾一条摘要指令。

    段里的 system 行跳过(它不属于要压缩的真实历史);已有摘要消息原样保留,
    这样请求前缀与主对话尽可能一致。
    """
    messages = [Message(role=MessageRole.SYSTEM, content=system_prompt)]
    messages.extend(msg for msg in segment if msg.role is not MessageRole.SYSTEM)
    messages.append(
        Message(
            role=MessageRole.USER,
            content=summary_instruction(has_previous=bool(previous_summary)),
        )
    )
    return messages


__all__ = [
    "SUMMARY_PREFIX",
    "CompactDecision",
    "CompactFailed",
    "SplitHistory",
    "decide",
    "fallback_ratios",
    "split_history",
    "summary_instruction",
    "summary_request",
]
