"""S10 T18：历史页的 chat 读服务（会话列表 / 小会话消息 / 大会话消息）。

真 PG 用例；PG 未运行自动跳过。守的契约（MEMORY §15、S10 §4.26）：

- 会话按最后活跃倒序、keyset 分页，active 即「当前」；
- 消息按 seq / 时间倒序取一页，返回时正序，`next` 是最早一条的游标；
- 工具只出名字与成败，参数与结果永不出服务。
"""

from __future__ import annotations

import datetime as dt
import uuid
from contextlib import contextmanager

import pytest

from aris.chat import history


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001
        return False


requires_pg = pytest.mark.skipif(
    not _pg_available(), reason="PostgreSQL 未运行（先 aris db start）"
)


@requires_pg
def test_session_and_message_pages(monkeypatch) -> None:
    from aris.store.db import connect

    cid = "hp_" + uuid.uuid4().hex[:8]
    sid_a = str(uuid.uuid4())
    sid_b = str(uuid.uuid4())
    base = dt.datetime(2026, 12, 1, 8, 0, tzinfo=dt.UTC)

    conn = connect()
    try:

        @contextmanager
        def fake_call(name, *args, **kwargs):
            assert name == "store.connect"
            yield conn

        monkeypatch.setattr(history, "call", fake_call)
        conn.execute(
            "INSERT INTO chat_sessions (session_id, cid, status, started_at, last_active)"
            " VALUES (%s::uuid, %s, 'closed', %s, %s)",
            (sid_a, cid, base, base + dt.timedelta(hours=2)),
        )
        conn.execute(
            "INSERT INTO chat_sessions (session_id, cid, status, started_at, last_active)"
            " VALUES (%s::uuid, %s, 'active', %s, %s)",
            (sid_b, cid, base + dt.timedelta(hours=3), base + dt.timedelta(hours=4)),
        )
        rows = [
            (sid_a, 1, "user", "早上好", base, None, None),
            (sid_a, 2, "assistant", "早上好呀", base + dt.timedelta(minutes=1), "[]", None),
            (sid_a, 3, "compact", "前面的摘要", base + dt.timedelta(minutes=2), None, 2),
            (sid_b, 1, "user", "下午好", base + dt.timedelta(hours=3), None, None),
        ]
        for sid, seq, kind, content, at, tools, covers in rows:
            conn.execute(
                "INSERT INTO chat_messages (cid, session_id, seq, kind, speaker, content,"
                " occurred_at, tools, covers_upto_seq) VALUES (%s, %s::uuid, %s, %s, %s, %s, %s,"
                " %s::jsonb, %s)",
                (
                    cid,
                    sid,
                    seq,
                    kind,
                    "user" if kind == "user" else "aris",
                    content,
                    at,
                    tools,
                    covers,
                ),
            )
        conn.commit()

        page = history.list_sessions(cid)
        assert [s["session_id"] for s in page["sessions"]] == [sid_b, sid_a]
        assert page["sessions"][0]["status"] == "active"
        assert page["sessions"][1]["message_count"] == 3
        assert page["next"] is None
        older = history.list_sessions(cid, limit=1, before=page["sessions"][0]["last_active"])
        assert [s["session_id"] for s in older["sessions"]] == [sid_a]

        # 小会话消息：倒序取一页再正序返回
        first = history.session_messages(cid, sid_a, limit=2)
        assert [m["content"] for m in first["messages"]] == ["早上好呀", "前面的摘要"]
        assert first["next"] == 2
        earlier = history.session_messages(cid, sid_a, before_seq=first["next"], limit=2)
        assert [m["content"] for m in earlier["messages"]] == ["早上好"]
        assert earlier["next"] is None
        # 工具标签只给名字与成败
        assert earlier["messages"][0]["tools"] == []

        # 大会话消息：跨会话按时间正序，可用 before 游标取更早
        recent = history.recent_messages(cid, limit=2)
        assert [m["content"] for m in recent["messages"]] == ["前面的摘要", "下午好"]
        assert recent["next"] is not None
        older_msgs = history.recent_messages(cid, before=recent["next"], limit=2)
        assert [m["content"] for m in older_msgs["messages"]] == ["早上好", "早上好呀"]
    finally:
        conn.rollback()
        conn.execute("DELETE FROM chat_sessions WHERE cid = %s", (cid,))
        conn.commit()
        conn.close()


def test_page_services_registered_on_bus() -> None:
    from aris.core import has_service

    assert has_service("chat.sessions.list")
    assert has_service("chat.history.session")
    assert has_service("chat.history.recent")
