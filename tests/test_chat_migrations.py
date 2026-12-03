"""chat 迁移测试：真实 PG 建表 / 部分唯一索引 / CHECK 约束 / 幂等（PG 未运行自动跳过）。"""

from __future__ import annotations

from contextlib import closing
from uuid import uuid4

import pytest

from aris.chat import migrations as chat_migrations
from aris.store.migrate import run as run_migrations


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001 —— 探测失败视为未运行
        return False


requires_pg = pytest.mark.skipif(
    not _pg_available(), reason="PostgreSQL 未运行（先 aris db start）"
)


@requires_pg
def test_migration_creates_tables() -> None:
    from aris.store.db import connect

    with closing(connect()) as conn:
        run_migrations(conn, migrations=chat_migrations.MIGRATIONS)
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables"
            " WHERE table_name IN ('chat_sessions', 'chat_messages')"
        ).fetchall()
        assert {row[0] for row in rows} == {"chat_sessions", "chat_messages"}


@requires_pg
def test_migration_idempotent() -> None:
    from aris.store.db import connect

    with closing(connect()) as conn:
        assert run_migrations(conn, migrations=chat_migrations.MIGRATIONS) == []


@requires_pg
def test_single_active_per_cid_enforced() -> None:
    """部分唯一索引：同 cid 第二个 active 必须被拒；closed 不受限。"""
    from aris.store.db import connect

    cid = f"test-{uuid4().hex[:12]}"
    try:
        with closing(connect()) as conn:
            run_migrations(conn, migrations=chat_migrations.MIGRATIONS)
            conn.execute("INSERT INTO chat_sessions (cid) VALUES (%s)", (cid,))
            with pytest.raises(Exception):  # noqa: B017 —— 唯一索引用例（ psycopg UniqueViolation）
                conn.execute("INSERT INTO chat_sessions (cid) VALUES (%s)", (cid,))
            conn.rollback()
            # closed 会话不受唯一索引约束
            conn.execute("INSERT INTO chat_sessions (cid, status) VALUES (%s, 'closed')", (cid,))
            conn.commit()
    finally:
        with closing(connect()) as conn:
            conn.execute("DELETE FROM chat_sessions WHERE cid = %s", (cid,))
            conn.commit()


@requires_pg
def test_kind_check_constraint() -> None:
    """kind 只允许 user / assistant / system / compact。"""
    from aris.store.db import connect

    cid = f"test-{uuid4().hex[:12]}"
    with closing(connect()) as conn:
        run_migrations(conn, migrations=chat_migrations.MIGRATIONS)
        row = conn.execute(
            "INSERT INTO chat_sessions (cid) VALUES (%s) RETURNING session_id", (cid,)
        ).fetchone()
        session_id = row[0]
        conn.commit()
        try:
            with pytest.raises(Exception):  # noqa: B017 —— CHECK 约束用例
                conn.execute(
                    "INSERT INTO chat_messages (cid, session_id, seq, kind, content, occurred_at)"
                    " VALUES (%s, %s, 1, 'bogus', '', now())",
                    (cid, session_id),
                )
            conn.rollback()
        finally:
            conn.execute("DELETE FROM chat_sessions WHERE cid = %s", (cid,))
            conn.commit()


@requires_pg
def test_message_row_roundtrip() -> None:
    """一条消息落库再读回：content / blocks / 思考链两列可写可读。"""
    import json

    from aris.store.db import connect

    cid = f"test-{uuid4().hex[:12]}"
    blocks = [
        {
            "type": "image",
            "path": "chat/media/x.webp",
            "mime": "image/webp",
            "width": 10,
            "height": 10,
            "bytes": 1,
            "sha256": "x",
        }
    ]
    reasoning = {"format": "test", "blocks": [{"a": 1}]}
    with closing(connect()) as conn:
        run_migrations(conn, migrations=chat_migrations.MIGRATIONS)
        row = conn.execute(
            "INSERT INTO chat_sessions (cid) VALUES (%s) RETURNING session_id", (cid,)
        ).fetchone()
        session_id = row[0]
        conn.execute(
            "INSERT INTO chat_messages (cid, session_id, seq, kind, content, blocks, tools,"
            " reasoning_content, reasoning_blocks, occurred_at)"
            " VALUES (%s, %s, 1, 'assistant', %s, %s, %s, %s, %s, now())",
            (
                cid,
                session_id,
                "正文",
                json.dumps(blocks),
                json.dumps([{"name": "t", "ok": True}]),
                "思考文本",
                json.dumps(reasoning),
            ),
        )
        conn.commit()
        try:
            read = conn.execute(
                "SELECT content, blocks, reasoning_content, reasoning_blocks FROM chat_messages"
                " WHERE session_id = %s AND seq = 1",
                (session_id,),
            ).fetchone()
            assert read[0] == "正文"
            assert read[1][0]["path"] == "chat/media/x.webp"
            assert read[2] == "思考文本"
            assert read[3]["blocks"] == [{"a": 1}]
        finally:
            conn.execute("DELETE FROM chat_sessions WHERE cid = %s", (cid,))
            conn.commit()
