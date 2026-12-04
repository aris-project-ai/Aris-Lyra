"""T8：三层存储测试（JSONL 双写 / 失败语义 / reindex 完整版；PG 未运行自动跳过）。"""

from __future__ import annotations

import fcntl
import json
from contextlib import closing
from pathlib import Path

import pytest

from aris.chat import history
from aris.chat.history import (
    PersistError,
    ReindexLocked,
    TurnRecord,
    append_events,
    load_context,
    persist_turn,
    reindex_forward,
    reindex_reverse,
)
from aris.infra import paths


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001 —— 探测失败视为未运行
        return False


requires_pg = pytest.mark.skipif(
    not _pg_available(), reason="PostgreSQL 未运行（先 aris db start）"
)


@pytest.fixture()
def data_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """<data>/ 重定向到临时目录（JSONL 与 instance.lock 都落在里面）。"""
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    return tmp_path


def make_record(session_id: str, cid: str = "c1", user_seq: int = 1) -> TurnRecord:
    return TurnRecord(
        cid=cid,
        session_id=session_id,
        user_text="[TUI] 你好",
        reply="你好呀",
        occurred_at=__import__("datetime").datetime.now(),
        user_seq=user_seq,
        assistant_seq=user_seq + 1,
        tools=[{"name": "web_search", "result": "结果"}],
    )


def _insert_session(conn: object, session_id: str, cid: str = "c1") -> None:
    # 先清同 cid 旧会话（测试可重入；消息随会话级联删除；避开 cid 唯一 active 索引）
    conn.execute("DELETE FROM chat_sessions WHERE cid = %s", (cid,))
    conn.commit()
    conn.execute(
        "INSERT INTO chat_sessions (session_id, cid) VALUES (%s::uuid, %s)",
        (session_id, cid),
    )
    conn.commit()


@requires_pg
def test_persist_turn_dual_write(data_env: Path) -> None:
    """先 JSONL 后 PG：事件齐全，PG 行可读回，会话行计数更新。"""
    from aris.store.db import connect

    sid = "11111111-1111-1111-1111-111111111111"
    with closing(connect()) as conn:
        _insert_session(conn, sid)
        persist_turn(make_record(sid), conn)
        # PG 行
        rows = conn.execute(
            "SELECT seq, kind, content, tools, speaker FROM chat_messages"
            " WHERE session_id = %s::uuid ORDER BY seq",
            (sid,),
        ).fetchall()
        assert [(r[0], r[1]) for r in rows] == [(1, "user"), (2, "assistant")]
        assert rows[0][2] == "[TUI] 你好"
        assert rows[1][3] == [{"name": "web_search", "ok": True}]
        assert rows[1][4] == "aris"
        counter = conn.execute(
            "SELECT turn_count FROM chat_sessions WHERE session_id = %s::uuid",
            (sid,),
        ).fetchone()
        assert counter[0] == 1
        # JSONL 事件
        part = data_env / "chat" / "sessions" / sid / "part-001.jsonl"
    assert part.is_file()
    events = [json.loads(line) for line in part.read_text(encoding="utf-8").splitlines()]
    assert [e["type"] for e in events] == [
        "turn_start",
        "user",
        "tool_call",
        "tool_result",
        "assistant",
        "turn_end",
    ]
    assert events[1]["payload"]["content"] == "[TUI] 你好"
    assert events[1]["seq"] == 1


@requires_pg
def test_jsonl_failure_continues(
    data_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """JSONL 写失败只 warning，PG 照常落库。"""
    from aris.store.db import connect

    sid = "22222222-2222-2222-2222-222222222222"
    # sessions_root 指向一个文件路径 → mkdir 必然失败
    blocker = data_env / "blocker"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(history, "sessions_root", lambda: blocker)
    with closing(connect()) as conn:
        _insert_session(conn, sid)
        persist_turn(make_record(sid), conn)
        rows = conn.execute(
            "SELECT COUNT(*) FROM chat_messages WHERE session_id = %s::uuid",
            (sid,),
        ).fetchone()
        assert rows[0] == 2


@requires_pg
def test_persist_failure_discards_turn(data_env: Path) -> None:
    """PG 同事务重试一次仍失败 → PersistError（调用方本轮作废）。"""
    from aris.store.db import connect

    with closing(connect()) as conn:
        record = make_record("99999999-9999-9999-9999-999999999999")  # 会话不存在 → FK 违例
        with pytest.raises(PersistError):
            persist_turn(record, conn)
        rows = conn.execute(
            "SELECT COUNT(*) FROM chat_messages WHERE session_id = %s::uuid",
            (record.session_id,),
        ).fetchone()
        assert rows[0] == 0  # 没有半截行


@requires_pg
def test_load_context_watermark(data_env: Path) -> None:
    """内存上下文 = 最后一条 compact + 水位线之后的消息。"""
    from aris.store.db import connect

    sid = "33333333-3333-3333-3333-333333333333"
    with closing(connect()) as conn:
        _insert_session(conn, sid)
        for seq, kind, content in [
            (1, "user", "一"),
            (2, "assistant", "答一"),
            (3, "compact", "摘要"),
            (4, "user", "二"),
        ]:
            conn.execute(
                "INSERT INTO chat_messages (cid, session_id, seq, kind, content, occurred_at)"
                " VALUES (%s, %s::uuid, %s, %s, %s, now())",
                ("c1", sid, seq, kind, content),
            )
        conn.execute(
            "UPDATE chat_messages SET covers_upto_seq = 2"
            " WHERE session_id = %s::uuid AND kind = %s",
            (sid, "compact"),
        )
        conn.commit()
        loaded = load_context(conn, sid)
        assert [r["content"] for r in loaded.rows] == ["摘要", "二"]
        assert loaded.next_seq == 5


@requires_pg
def test_reindex_forward_rebuilds(data_env: Path) -> None:
    """正向：JSONL → PG 重建（含工具聚合与坏行跳过）。"""
    from aris.store.db import connect

    sid = "44444444-4444-4444-4444-444444444444"
    append_events(
        sid,
        "c1",
        [
            ("turn_start", 1, {}),
            ("user", 1, {"content": "[TUI] 问"}),
            ("tool_call", 1, {"name": "搜索"}),
            ("tool_result", 1, {"result": "答"}),
            ("assistant", 2, {"content": "复", "reasoning_content": "想"}),
            ("turn_end", 2, {}),
        ],
    )
    # 坏行 + 未知会话的合法行（应被跳过 / 按事件 cid 处理）
    part = data_env / "chat" / "sessions" / sid / "part-001.jsonl"
    with part.open("a", encoding="utf-8") as handle:
        handle.write("{broken json" + "\n")
    with closing(connect()) as conn:
        result = reindex_forward(conn)
        assert result.bad_lines == 1
        assert result.rows_rebuilt >= 2
        rows = conn.execute(
            "SELECT seq, kind, content, tools, reasoning_content FROM chat_messages"
            " WHERE session_id = %s::uuid ORDER BY seq",
            (sid,),
        ).fetchall()
        assert [(r[0], r[1], r[2]) for r in rows] == [
            (1, "user", "[TUI] 问"),
            (2, "assistant", "复"),
        ]
        assert rows[1][3] == [{"name": "搜索", "ok": True}]
        assert rows[1][4] == "想"


@requires_pg
def test_reindex_reverse_backfills(data_env: Path) -> None:
    """反向：PG 有 JSONL 无的行补写回 JSONL；幂等。"""
    from aris.store.db import connect

    sid = "55555555-5555-5555-5555-555555555555"
    with closing(connect()) as conn:
        _insert_session(conn, sid)
        conn.execute(
            "INSERT INTO chat_messages (cid, session_id, seq, kind, content, occurred_at)"
            " VALUES (%s, %s::uuid, 1, %s, %s, now())",
            ("c1", sid, "user", "只存在 PG 的消息"),
        )
        conn.commit()
        first = reindex_reverse(conn, session_id=sid)
        assert first.backfilled_events == 1
        second = reindex_reverse(conn, session_id=sid)
        assert second.backfilled_events == 0  # 幂等
        part = data_env / "chat" / "sessions" / sid / "part-001.jsonl"
        events = [json.loads(line) for line in part.read_text(encoding="utf-8").splitlines()]
        assert events[0]["payload"]["content"] == "只存在 PG 的消息"
        assert events[0]["payload"]["backfilled"] is True


@requires_pg
def test_reindex_refuses_when_locked(
    data_env: Path,
) -> None:
    """instance.lock 被占用 → ReindexLocked（应用在跑）。"""
    lock_path = data_env / "state" / "instance.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    from aris.store.db import connect

    with lock_path.open("w") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(connect()) as conn, pytest.raises(ReindexLocked):
            reindex_forward(conn)
