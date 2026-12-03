"""chat 会话与消息建表迁移（owner="chat"，import 即登记，由 `store.migrate` 统一执行）。

契约：`docs/process/v1.0.0-plan.md` §4.4「上下文存储」；
`docs/process/v1/S6-message-content-model.md` §4.2。

- `chat_sessions`：会话行——**无标题**（单一会话按空闲轮换，标题无显示面）、
  **不存 compact 水位线**（水位线在 compact 消息行的 `covers_upto_seq` 上）；
  每 `cid` 至多一个 `active`，部分唯一索引强制（§4.4 会话状态机）；
- `chat_messages`：逐条原文——`content` 含段头（唯一文本真值）、`blocks` 资源索引、
  思考链两列（可存可读、**不参与检索**：刻意不建任何索引）；`(session_id, seq)` 主键；
- PG 是可重建物化结果（JSONL 为留档，T8）；历史页分页按 `(session_id, seq DESC)` 读取。
"""

from __future__ import annotations

from typing import Any

from ..store.migrate import Migration, register

SESSIONS_TABLE = "chat_sessions"
MESSAGES_TABLE = "chat_messages"
OWNER = "chat"


def _create_tables(conn: Any) -> None:
    """建两表 + 索引（幂等，全部 IF NOT EXISTS）。"""
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {SESSIONS_TABLE} (
            cid          text        NOT NULL,
            session_id   uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
            sources      jsonb       NOT NULL DEFAULT '[]'::jsonb,
            started_at   timestamptz NOT NULL DEFAULT now(),
            last_active  timestamptz NOT NULL DEFAULT now(),
            turn_count   integer     NOT NULL DEFAULT 0,
            token_total  bigint      NOT NULL DEFAULT 0,
            status       text        NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'closed'))
        )
        """
    )
    # 每 cid 至多一个 active（会话状态机，§4.4）
    conn.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {SESSIONS_TABLE}_cid_active_uniq "
        f"ON {SESSIONS_TABLE} (cid) WHERE status = 'active'"
    )
    # 历史页列表：按角色取最近会话
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS {SESSIONS_TABLE}_cid_recent "
        f"ON {SESSIONS_TABLE} (cid, last_active DESC)"
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {MESSAGES_TABLE} (
            cid               text        NOT NULL,
            session_id        uuid        NOT NULL
                REFERENCES {SESSIONS_TABLE} (session_id) ON DELETE CASCADE,
            seq               bigint      NOT NULL,
            kind              text        NOT NULL
                CHECK (kind IN ('user', 'assistant', 'system', 'compact')),
            speaker           text        NOT NULL DEFAULT '',
            sender_label      text        NOT NULL DEFAULT '',
            source            jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
            expects_reply     boolean     NOT NULL DEFAULT false,
            content           text        NOT NULL DEFAULT '',
            blocks            jsonb       NOT NULL DEFAULT '[]'::jsonb,
            tools             jsonb,
            reasoning_content text,
            reasoning_blocks  jsonb,
            occurred_at       timestamptz NOT NULL,
            covers_upto_seq   bigint,
            PRIMARY KEY (session_id, seq)
        )
        """
    )
    # 历史页消息分页：向上滚动取更早（seq < ?）
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS {MESSAGES_TABLE}_session_recent "
        f"ON {MESSAGES_TABLE} (session_id, seq DESC)"
    )


# chat 的迁移清单（暴露给测试隔离使用；import 本模块即完成登记）
MIGRATIONS: tuple[Migration, ...] = (
    Migration(owner=OWNER, version=1, name="chat_sessions_and_messages", up=_create_tables),
)

register(MIGRATIONS)
