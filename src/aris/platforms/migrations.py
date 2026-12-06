"""platforms 模块的数据库迁移（S9）：入站 event_id 去重表。

§4.4：去重发生在平台层（`platforms/adapters/matrix/sync.py`），记录保留在数据库，
不做 LRU 淘汰——`INSERT ... ON CONFLICT DO NOTHING`，冲突即重复。
"""

from __future__ import annotations

from typing import Any

from ..store.migrate import Migration, register

DEDUP_TABLE = "platform_events"
OWNER = "platforms"


def _create_dedup(conn: Any) -> None:
    """建去重表（owner 内 version 递增；主键 = (account, event_id)）。"""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {DEDUP_TABLE} (
                account    text        NOT NULL,
                event_id   text        NOT NULL,
                chat_id    text        NOT NULL,
                received_at timestamptz NOT NULL DEFAULT now(),
                PRIMARY KEY (account, event_id)
            )
            """
        )
        cur.execute(
            f"CREATE INDEX IF NOT EXISTS {DEDUP_TABLE}_chat_idx ON {DEDUP_TABLE} (account, chat_id)"
        )


MIGRATIONS: list[Migration] = [
    Migration(owner=OWNER, version=1, name="入站 event_id 去重记录", up=_create_dedup),
]


def register_migrations() -> None:
    """模块级登记（调用方 = platforms.register；AGENTS §6：可关模块迁移收进 register）。"""
    register(MIGRATIONS)


__all__ = ["DEDUP_TABLE", "MIGRATIONS", "register_migrations"]
