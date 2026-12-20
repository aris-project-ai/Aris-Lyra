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

from datetime import UTC, datetime

from ..backends.base import EntityRow, MemoryBackend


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


__all__ = ["resolve_speaker"]
