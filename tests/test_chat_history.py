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
from support.marks import requires_pg


@pytest.fixture()
def data_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """<data>/ 重定向到临时目录（JSONL 与 instance.lock 都落在里面）。

    全新库上不假设 `chat_sessions` 已存在：PG 用例自己保证 schema
    （CI integration 档的 `aris db init` → `db migrate` 之后库表可能仍不全）。
    """
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    from aris.store.db import connect
    from aris.store.migrate import run as run_migrations

    with closing(connect()) as conn:
        run_migrations(conn)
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


# ---------------------------------------------------------------- chat.history.read（S10 T8b）


@requires_pg
def test_history_read_paginates_filters_and_hides_reasoning(monkeypatch) -> None:
    """分页不重不漏；默认只给真实对话；思考链两列永不出服务。"""
    import datetime as dt
    import uuid
    from contextlib import contextmanager

    from aris.store.db import connect

    cid = "hr_" + uuid.uuid4().hex[:8]
    other_cid = cid + "_other"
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
        sid_other = str(uuid.uuid4())
        for sid, who in ((sid_a, cid), (sid_b, cid), (sid_other, other_cid)):
            # 同一 cid 只能有一个 active（部分唯一索引），这里只是历史，统一 closed
            conn.execute(
                "INSERT INTO chat_sessions (session_id, cid, status)"
                " VALUES (%s::uuid, %s, 'closed')",
                (sid, who),
            )
        rows = [
            # session A：user / assistant / compact / system
            (sid_a, 1, "user", "你好", base),
            (sid_a, 2, "assistant", "你好呀", base + dt.timedelta(minutes=1)),
            (sid_a, 3, "compact", "之前的摘要", base + dt.timedelta(minutes=2)),
            (sid_a, 4, "system", "系统提示", base + dt.timedelta(minutes=3)),
            # session B：跨会话按时间继续
            (sid_b, 1, "user", "第二段", base + dt.timedelta(hours=1)),
            (sid_b, 2, "assistant", "第二段回复", base + dt.timedelta(hours=1, minutes=1)),
        ]
        for sid, seq, kind, content, at in rows:
            conn.execute(
                "INSERT INTO chat_messages (cid, session_id, seq, kind, speaker, content,"
                " occurred_at, reasoning_content, reasoning_blocks, tools)"
                " VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)",
                (
                    cid,
                    sid,
                    seq,
                    kind,
                    "user" if kind == "user" else "aris",
                    content,
                    at,
                    "思考过程",
                    "[]",
                    "[]",
                ),
            )
        conn.execute(
            "INSERT INTO chat_messages (cid, session_id, seq, kind, content, occurred_at)"
            " VALUES (%s, %s::uuid, 1, 'user', '别人的消息', %s)",
            (other_cid, sid_other, base),
        )
        conn.commit()

        # 默认 kinds：只有 user / assistant，按 (occurred_at, session_id, seq) 升序
        page = history.read_history(cid, limit=100)
        got = [(m["kind"], m["content"]) for m in page["messages"]]
        assert got == [
            ("user", "你好"),
            ("assistant", "你好呀"),
            ("user", "第二段"),
            ("assistant", "第二段回复"),
        ]
        assert page["next"] is None
        # 字段白名单：思考链 / 工具永远不出服务
        assert set(page["messages"][0]) == {
            "session_id",
            "seq",
            "kind",
            "speaker",
            "sender_label",
            "source",
            "content",
            "occurred_at",
            "covers_upto_seq",
            "ref",
        }
        assert page["messages"][0]["ref"] == f"{sid_a}:1"

        # keyset 分页：每页 2 条，跟 next 走完，不重不漏
        collected: list[str] = []
        cursor = None
        while True:
            part = history.read_history(cid, after=cursor, limit=2)
            collected.extend(m["content"] for m in part["messages"])
            cursor = part["next"]
            if cursor is None:
                break
        assert collected == ["你好", "你好呀", "第二段", "第二段回复"]

        # 显式要 compact：派生行可读，带 covers_upto_seq
        compact = history.read_history(cid, kinds=("compact",))
        assert [m["content"] for m in compact["messages"]] == ["之前的摘要"]

        # 会话 / 时间过滤
        only_b = history.read_history(cid, session_id=sid_b)
        assert {m["session_id"] for m in only_b["messages"]} == {sid_b}
        early = history.read_history(cid, until=base + dt.timedelta(minutes=5))
        assert len(early["messages"]) == 2
    finally:
        conn.rollback()  # 用例中途失败时事务可能已中止，先回滚再清理
        conn.execute("DELETE FROM chat_sessions WHERE cid = ANY(%s)", ([cid, other_cid],))
        conn.commit()
        conn.close()


def test_history_read_registered_on_bus() -> None:
    """chat 在 register() 里 provide chat.history.read（S6 §8.8 的欠账）。"""
    from aris.core import has_service

    assert has_service("chat.history.read")
