"""门控判定（§4.4 门控档位，2026-11-01/11/13 定）。

- `always`（私聊默认）：全回；
- `only_trigger`（群聊默认）：@我 / 回复我 / `/#` 前缀才进对话；
- `probability`：没被唤起的消息按概率决定是否回（白名单内生效）；
- `decision_batch`：攒批决策（S11 决策引擎）；本批降级 probability（§4.12 硬原则：
  不以决策模型存在为前提，无决策模型按概率/规则降级）——**攒批器本体 S11 落**。

触发类型（InboundMessage.trigger 口径）：direct（私聊）/ mention（@）/ slash（/# 前缀，
含未命中控制项的「指定对模型说话」）/ probability / decision。
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from .config import GateConfig


@dataclass(frozen=True)
class GateVerdict:
    """门控判定结果。"""

    allowed: bool
    trigger: str  # direct / mention / slash / probability / decision
    reason: str = ""  # 不放行时的原因（日志用）


def classify(
    *,
    chat_type: str,
    is_mention: bool,
    is_reply_to_bot: bool,
    is_slash: bool,
) -> str:
    """触发类型：direct / mention / slash（direct = 私聊本身即触发）。"""
    if is_slash:
        return "slash"
    if chat_type == "private":
        return "direct"
    if is_mention:
        return "mention"
    return "probability"  # 群聊普通消息：走概率 / 决策档判定


def evaluate(
    *,
    gate: str,
    trigger: str,
    is_reply_to_bot: bool,
    probability: float,
) -> GateVerdict:
    """按档位判定是否回。`decision_batch` 降级 probability（S11 接引擎）。"""
    if gate == "always":
        return GateVerdict(True, trigger)
    if gate == "only_trigger":
        if trigger in ("direct", "mention", "slash") or is_reply_to_bot:
            return GateVerdict(True, trigger)
        return GateVerdict(False, trigger, "only_trigger：非触发消息")
    if gate == "decision_batch":
        if trigger in ("direct", "mention", "slash") or is_reply_to_bot:
            return GateVerdict(True, trigger)  # 已触发：直接进对话，不走攒批决策
        return GateVerdict(False, trigger, "decision_batch：进待判队列")
    if gate == "probability":
        if trigger in ("direct", "mention", "slash") or is_reply_to_bot:
            return GateVerdict(True, trigger)  # 已触发：不再掷骰子
        if random.random() < probability:
            return GateVerdict(True, "probability")
        return GateVerdict(False, trigger, f"probability<{probability} 未命中")
    return GateVerdict(False, trigger, f"未知档位 {gate}")


def resolve_gate(
    *, chat_type: str, gate_override: str | None, defaults: GateConfig
) -> tuple[str, float]:
    """`[[chats]]` 覆盖 → gate_defaults.<type>（未列的聊天走默认）。"""
    if gate_override is not None:
        gate = gate_override
    elif chat_type == "private":
        gate = defaults.private
    else:
        gate = defaults.group
    return gate, defaults.probability


def is_slash_command(text: str) -> tuple[bool, str, str]:
    """`/#` 前缀识别：→ (是否命令, 命令名, 参数)。未命中控制项表时 caller 剥前缀。"""
    text = text.strip()
    if not text.startswith("/#"):
        return False, "", ""
    rest = text[2:].strip()
    name, _, arg = rest.partition(" ")
    return True, name, arg.strip()


__all__ = ["GateVerdict", "classify", "evaluate", "is_slash_command", "resolve_gate"]
