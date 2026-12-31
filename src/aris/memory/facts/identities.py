"""平台身份 → 实体(`MEMORY.md` §14)。

- 身份来自消息信封(`speaker` + `sender_label`),**绝不解码段头文字**;
- 主键 `(cid, platform, user_id)`,**昵称不是标识**:有人把昵称改成别人的名字,
  不能因此合并成同一个人;
- **解析不到就新建一个只带平台身份的实体,不按 `last_seen` 兜底**——
  兜底会把 A 的话记到 B 头上,比忘记更糟。

昵称变更历史由 `link_identity` 维护;「下轮注入 System Tip」属于请求组装,
归 T15 的上下文收编(见 `S10-memory-character.md` 的 T15)。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from ..backends.base import EntityRow, MemoryBackend

# 进程内「已提示过的昵称」:只在变化时提示一次(重启后可能重复提示一次,可接受)
_seen_nicknames: dict[tuple[str, str, str], str] = {}


def reset_tip_state() -> None:
    """清空昵称提示状态(测试与切配置档用)。"""
    _seen_nicknames.clear()


def resolve_speaker(
    backend: MemoryBackend,
    cid: str,
    *,
    platform: str,
    user_id: str,
    nickname: str | None = None,
    account_id: str | None = None,
    seen_at: datetime | None = None,
) -> str:
    """平台身份 → `entity_id`;没有就建一个只带该身份的实体并返回它。"""
    moment = seen_at or datetime.now(UTC)
    entity_id = backend.resolve_identity(cid, platform=platform, user_id=user_id)
    if entity_id:
        backend.link_identity(
            cid,
            entity_id,
            platform=platform,
            user_id=user_id,
            account_id=account_id,
            nickname=nickname,
            seen_at=moment,
        )
        return entity_id
    name = (nickname or "").strip() or f"用户_{user_id[-6:]}"
    entity_id = backend.upsert_entity(
        EntityRow(
            entity_id="",
            cid=cid,
            type="person",
            name=name,
            importance=50,  # 有直接对话的来源默认分(§5.4)
            importance_source="default",
            first_seen=moment,
            last_seen=moment,
        )
    )
    backend.link_identity(
        cid,
        entity_id,
        platform=platform,
        user_id=user_id,
        account_id=account_id,
        nickname=nickname,
        seen_at=moment,
    )
    return entity_id


def identity_tips(backend: MemoryBackend, cid: str) -> list[str]:
    """昵称变更提示(`MEMORY.md` §14):`System Tip: 旧名 更名为 新名(本地时间)`。

    只在昵称真的变化时提示;第一次见到某个身份只登记不提示。
    """
    tips: list[str] = []
    for row in backend.list_identities(cid):
        key = (cid, str(row.get("platform") or ""), str(row.get("user_id") or ""))
        current = str(row.get("nickname") or "")
        previous = _seen_nicknames.get(key)
        _seen_nicknames[key] = current
        if not previous or not current or previous == current:
            continue
        history = row.get("nickname_history") or []
        if isinstance(history, str):
            try:
                history = json.loads(history)
            except json.JSONDecodeError:
                history = []
        moment = ""
        for item in reversed(history):
            if isinstance(item, dict) and item.get("name") == current and item.get("at"):
                try:
                    moment = (
                        datetime.fromisoformat(str(item["at"]))
                        .astimezone()
                        .strftime("%Y-%m-%d %H:%M")
                    )
                except ValueError:
                    moment = str(item["at"])
                break
        suffix = f"({moment})" if moment else ""
        tips.append(f"System Tip: {previous} 更名为 {current}{suffix}")
    return tips


__all__ = ["identity_tips", "reset_tip_state", "resolve_speaker"]
