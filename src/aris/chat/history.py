"""chat 三层存储：JSONL 留档 + PG 物化 + reindex（§4.4、§4.27⑩）。

- 每轮结束写一次：**先 JSONL（失败只 warning）后 PG（同事务重试一次，仍失败抛
  PersistError → 调用方本轮作废 + 系统提示「本轮未保存」）**；落库同步，
  commit 成功才返回；流式增量不落盘；不做轮首写 user；
- JSONL 事件 envelope：{"ts", "session_id", "cid", "seq", "type", "payload"}，
  一行一个事件（turn_start / user / tool_call / tool_result / assistant / turn_end /
  compact），该轮事件一起追加；文件 `<data>/chat/sessions/<session_id>/part-NNN.jsonl`，
  按 32 MiB 切分；seq 为消息级序号（工具事件挂在其所属 user 消息的 seq 上）；
- PG 是可重建物化结果：`reindex_forward` 从 JSONL 重建 PG（逐行损坏检测，坏行跳过）；
  `reindex_reverse` 在 JSONL 落后时以 PG 为准反向补写（工具参数 / 结果不可恢复，
  只补紧凑字段）；reindex 全程持 `<data>/state/instance.lock`（flock，非阻塞）。
"""

from __future__ import annotations

import datetime
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, cast

from loguru import logger

from ..infra import instance_lock, paths
from .migrations import MESSAGES_TABLE, SESSIONS_TABLE

if TYPE_CHECKING:
    from psycopg import Connection

    PgConnection = Connection[Any]
from aris.service.chat.history import (
    ChatSessionSummary,
    HistoryMessage,
    HistoryReadPage,
    RecentMessagesPage,
    SessionListPage,
    SessionMessagesPage,
)
from aris.service.chat.history import latest as bus_chat_history_latest
from aris.service.chat.history import read as bus_chat_history_read
from aris.service.chat.history import recent as bus_chat_history_recent
from aris.service.chat.history import session as bus_chat_history_session
from aris.service.chat.sessions import list as bus_chat_sessions_list
from aris.service.store import connect as bus_store_connect

JSONL_MAX_BYTES_DEFAULT = 33554432  # 32 MiB（chat.toml 可配，超出切 part）
EVENT_TYPES = ("turn_start", "user", "tool_call", "tool_result", "assistant", "compact", "turn_end")


class PersistError(RuntimeError):
    """PG 落库失败（重试后仍失败）→ 调用方本轮作废（§4.27⑩）。"""


class ReindexLocked(RuntimeError):
    """reindex 拿不到 instance.lock（应用在跑）时拒绝执行。"""


@dataclass
class TurnRecord:
    """一轮的落库载荷（ChatSession 轮次结束时组装）。"""

    cid: str
    session_id: str
    user_text: str
    reply: str
    occurred_at: datetime.datetime
    user_seq: int
    assistant_seq: int
    tools: list[dict] = field(default_factory=list)  # [{"name", "result"}]（JSONL 记全）
    reasoning_content: str | None = None
    reasoning_blocks: dict | list | None = None
    source_platform: str = "tui"
    speaker: str = "user"  # 大会话聚类依赖 speaker（§8.6 可还原性）
    sender_label: str = ""


# ---------- JSONL 留档 ----------


def naive_local(dt: datetime.datetime | None) -> datetime.datetime | None:
    """PG 的 timestamptz 是 aware；chat 内部统一 naive 本地时间（与 datetime.now() 可混算）。"""
    if dt is not None and dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    return dt


def sessions_root() -> Path:
    """JSONL 留档根：<data>/chat/sessions/（首次使用创建，不强塞 REQUIRED_DIRS）。"""
    return paths.data_root() / "chat" / "sessions"


def _jsonl_max_bytes() -> int:
    """单 part 上限（chat.toml 的 history_jsonl_max_bytes）。"""
    from .conf import get_chat_config

    return get_chat_config().history_jsonl_max_bytes


def jsonl_enabled() -> bool:
    """JSONL 留档开关（chat.toml）。"""
    from .conf import get_chat_config

    return get_chat_config().history_jsonl_enabled


def _current_part(session_dir: Path) -> Path:
    """当前写入的 part 文件：超过 32 MiB 切下一个（part-001、part-002 ...）。"""
    limit = _jsonl_max_bytes()
    index = 1
    while True:
        candidate = session_dir / ("part-" + str(index).zfill(3) + ".jsonl")
        if not candidate.exists() or candidate.stat().st_size < limit:
            return candidate
        index += 1


def append_events(
    session_id: str,
    cid: str,
    events: list[tuple[str, int, dict]],
    *,
    now: datetime.datetime | None = None,
) -> Path | None:
    """一轮的事件一起追加到 JSONL；返回写入的文件（关闭 / 失败返回 None 并记 warning）。"""
    if not jsonl_enabled() or not events:
        return None
    ts = (now or datetime.datetime.now()).isoformat()
    payload_lines: list[str] = []
    for etype, seq, payload in events:
        envelope = {
            "ts": ts,
            "session_id": session_id,
            "cid": cid,
            "seq": seq,
            "type": etype,
            "payload": payload,
        }
        payload_lines.append(json.dumps(envelope, ensure_ascii=False))
    try:
        session_dir = sessions_root() / session_id
        session_dir.mkdir(parents=True, exist_ok=True)
        target = _current_part(session_dir)
        with target.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(payload_lines) + "\n")
        return target
    except OSError as exc:
        logger.warning(f"JSONL 留档写入失败（session={session_id}）：{exc}；继续写 PG")
        return None


# ---------- PG 双写（§4.27⑩：失败同事务重试一次，仍失败本轮作废） ----------


def _write_pg_rows(record: TurnRecord, conn: PgConnection) -> None:
    """单事务：插 user / assistant 两行 + 更新会话行计数与 last_active。"""
    source = json.dumps({"platform": record.source_platform})
    conn.execute(
        "INSERT INTO " + MESSAGES_TABLE + " (cid, session_id, seq, kind, speaker, sender_label,"
        " source, content, blocks, occurred_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s)",
        (
            record.cid,
            record.session_id,
            record.user_seq,
            "user",
            "user",
            "",
            source,
            record.user_text,
            "[]",
            record.occurred_at,
        ),
    )
    tools = json.dumps([{"name": t["name"], "ok": True} for t in record.tools])
    reasoning_blocks = (
        json.dumps(record.reasoning_blocks, ensure_ascii=False)
        if record.reasoning_blocks is not None
        else None
    )
    conn.execute(
        "INSERT INTO " + MESSAGES_TABLE + " (cid, session_id, seq, kind, speaker, content, tools,"
        " reasoning_content, reasoning_blocks, occurred_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s)",
        (
            record.cid,
            record.session_id,
            record.assistant_seq,
            "assistant",
            "aris",
            record.reply,
            tools,
            record.reasoning_content,
            reasoning_blocks,
            record.occurred_at,
        ),
    )
    conn.execute(
        "UPDATE " + SESSIONS_TABLE + " SET last_active = now(), turn_count = turn_count + 1"
        " WHERE session_id = %s",
        (record.session_id,),
    )


def persist_turn(record: TurnRecord, conn: PgConnection) -> None:
    """先 JSONL 后 PG；PG 同事务重试一次，仍失败抛 PersistError（本轮作废语义）。"""
    events: list[tuple[str, int, dict]] = [("turn_start", record.user_seq, {})]
    events.append(
        (
            "user",
            record.user_seq,
            {
                "content": record.user_text,
                "speaker": record.speaker,
                "sender_label": record.sender_label,
                "source": {"platform": record.source_platform},
                "occurred_at": record.occurred_at.isoformat(),
            },
        )
    )
    for tool in record.tools:
        events.append(("tool_call", record.user_seq, {"name": tool["name"]}))
        events.append(("tool_result", record.user_seq, {"result": tool.get("result", "")}))
    events.append(
        (
            "assistant",
            record.assistant_seq,
            {
                "content": record.reply,
                "reasoning_content": record.reasoning_content,
                "speaker": "aris",
                "occurred_at": record.occurred_at.isoformat(),
            },
        )
    )
    events.append(("turn_end", record.assistant_seq, {}))
    append_events(record.session_id, record.cid, events, now=record.occurred_at)
    last_error: Exception | None = None
    for attempt in (1, 2):
        try:
            with conn.transaction():
                _write_pg_rows(record, conn)
            return
        except Exception as exc:  # noqa: BLE001 —— §4.27⑩：同事务重试一次
            last_error = exc
            logger.warning(
                f"轮次落库失败（第 {attempt} 次，session={record.session_id}）："
                f"{type(exc).__name__}: {exc}",
            )
    raise PersistError(str(last_error)) from last_error


def persist_buffered_user_rows(
    cid: str,
    session_id: str,
    rows: list[dict],
    conn: PgConnection,
) -> int:
    """命中冲刷：单事务写一批「未落库的用户正文」user 行 + JSONL（§4.4 / §8.9）。

    rows 元素：{seq, text, sender_label, platform, event_id, occurred_at}。
    seq 由调用方在会话串行点分配；只随命中调用，判「不说」永不落库。
    """
    if not rows:
        return 0
    events: list[tuple[str, int, dict]] = [
        (
            "user",
            int(row["seq"]),
            {
                "content": row["text"],
                "speaker": "user",
                "sender_label": row["sender_label"],
                "source": {
                    "platform": row["platform"],
                    "event_id": row["event_id"],
                },
                "occurred_at": row["occurred_at"].isoformat(),
            },
        )
        for row in rows
    ]
    append_events(session_id, cid, events, now=rows[-1]["occurred_at"])
    last_error: Exception | None = None
    for attempt in (1, 2):
        try:
            with conn.transaction():
                for row in rows:
                    source = json.dumps(
                        {"platform": row["platform"], "event_id": row["event_id"]},
                        ensure_ascii=False,
                    )
                    conn.execute(
                        "INSERT INTO "
                        + MESSAGES_TABLE
                        + " (cid, session_id, seq, kind, speaker, sender_label,"
                        " source, content, blocks, occurred_at)"
                        " VALUES (%s, %s, %s, 'user', 'user', %s, %s::jsonb, %s, '[]'::jsonb, %s)",
                        (
                            cid,
                            session_id,
                            int(row["seq"]),
                            row["sender_label"],
                            source,
                            row["text"],
                            row["occurred_at"],
                        ),
                    )
            return len(rows)
        except Exception as exc:  # noqa: BLE001 —— 与 persist_turn 同口径：同事务重试一次
            last_error = exc
            logger.warning(
                f"冲刷落库失败（第 {attempt} 次，session={session_id}）："
                f"{type(exc).__name__}: {exc}"
            )
    raise PersistError(str(last_error)) from last_error


# ---------- 内存上下文组装（①：由 PG 消息按 compact 水位线组装） ----------


@dataclass
class LoadedContext:
    """从 PG 组装的内存上下文（水位线之后的消息 + 下一个事件 seq）。"""

    rows: list[dict] = field(default_factory=list)  # {seq, kind, content, blocks, reasoning_*}
    next_seq: int = 1


def load_context(conn: PgConnection, session_id: str) -> LoadedContext:
    """组装内存上下文：最后一条 compact 行 + seq > covers_upto_seq 的消息（§4.4）。

    摘要行本身也返回(排在 rows 最前,kind=compact)——它就是「上次摘要」,
    丢掉了滚动合并就没有前情(契约 §8)。
    """
    compact = conn.execute(
        (
            "SELECT seq, COALESCE(covers_upto_seq, 0), content FROM "
            + MESSAGES_TABLE
            + " WHERE session_id = %s AND kind = %s ORDER BY seq DESC LIMIT 1"
        ),
        (session_id, "compact"),
    ).fetchone()
    watermark = compact[1] if compact else 0
    rows = conn.execute(
        (
            "SELECT seq, kind, speaker, content, blocks, tools,"
            " reasoning_content, reasoning_blocks, occurred_at FROM "
            + MESSAGES_TABLE
            + " WHERE session_id = %s AND seq > %s"
            " AND (%s::bigint IS NULL OR seq <> %s::bigint) ORDER BY seq ASC"
        ),
        (session_id, watermark, compact[0] if compact else None, compact[0] if compact else None),
    ).fetchall()
    max_row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) FROM " + MESSAGES_TABLE + " WHERE session_id = %s",
        (session_id,),
    ).fetchone()
    assert max_row is not None
    max_seq = max_row[0]
    items = (
        [
            {
                "seq": compact[0],
                "kind": "compact",
                "speaker": "aris",
                "content": compact[2] or "",
                "blocks": None,
                "tools": None,
                "reasoning_content": None,
                "reasoning_blocks": None,
                "occurred_at": None,
                "covers_upto_seq": compact[1],
            }
        ]
        if compact
        else []
    )
    items.extend(
        {
            "seq": row[0],
            "kind": row[1],
            "speaker": row[2],
            "content": row[3],
            "blocks": row[4],
            "tools": row[5],
            "reasoning_content": row[6],
            "reasoning_blocks": row[7],
            "occurred_at": naive_local(row[8]),
        }
        for row in rows
    )
    return LoadedContext(rows=items, next_seq=max_seq + 1)


def write_compact_row(
    conn: PgConnection,
    *,
    cid: str,
    session_id: str,
    seq: int,
    summary: str,
    covers_upto_seq: int,
    occurred_at: datetime.datetime | None = None,
) -> None:
    """写一条 `kind=compact` 的会话历史行(自带水位线 `covers_upto_seq`)。

    它是小会话摘要节点:内容属于 Aris 自己的记忆,读取时按 `[记忆·对话摘要]`
    的 user 消息还原(见 `load_context`)。
    """
    moment = occurred_at or datetime.datetime.now()
    with conn.transaction():
        conn.execute(
            "INSERT INTO " + MESSAGES_TABLE + " (cid, session_id, seq, kind, speaker,"
            " content, occurred_at, covers_upto_seq)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (cid, session_id, seq, "compact", "aris", summary, moment, covers_upto_seq),
        )


# ---------- 读服务：chat.history.read（S6 欠账，S10 T8b 落地） ----------

# 一页最多多少条：分页给记忆做存量回填，太大等于没分页
HISTORY_READ_DEFAULT_LIMIT = 200
HISTORY_READ_MAX_LIMIT = 1000
# 默认只给真实对话；compact / system 是派生行，需要时由调用方显式要
HISTORY_READ_DEFAULT_KINDS = ("user", "assistant")

# 游标 = 排序键 (occurred_at, session_id, seq)，与 ORDER BY 完全一致
HistoryCursor = tuple[datetime.datetime, str, int]


def read_history(
    cid: str,
    *,
    session_id: str | None = None,
    since: datetime.datetime | None = None,
    until: datetime.datetime | None = None,
    kinds: tuple[str, ...] = HISTORY_READ_DEFAULT_KINDS,
    after: HistoryCursor | None = None,
    limit: int = HISTORY_READ_DEFAULT_LIMIT,
    include_content: bool = True,
) -> HistoryReadPage:
    """`chat.history.read`：分页读某个角色的历史原文（只读，无副作用）。

    给记忆侧做存量回填用（`MEMORY.md` §9.1 / §10）：记忆库不存逐条原文，
    需要时经总线来 chat 取，**不 import、不直接读 chat 的表**。chat 缺失时由调用方
    （记忆）记 warning 并跳过，不是这里的责任。

    - **只返回 `content` 与信封字段**：`reasoning_content` / `reasoning_blocks` /
      `tools` 一律不出这个服务（S6 §7：思考链两列不得参与检索、摘要输入与上下文组装）；
    - keyset 分页：按 `(occurred_at, session_id, seq)` 升序，把返回的 `next` 原样传回
      `after` 即可取下一页，读到 `next is None` 为止；
    - 默认 `kinds=("user", "assistant")`，`compact` / `system` 是派生行，需要时显式传；
    - 每条带 `ref`（`<session_id>:<seq>`），可直接用作 `memory_chunks.source_ref.id`；
    - `include_content=False` 只给信封（时间 / 种类 / 说话者），用于大会话聚类这种
      只数时间点的消费方，避免把十万条正文读进内存。
    """
    if limit <= 0:
        raise ValueError(f"limit 必须为正，得到 {limit}")
    limit = min(int(limit), HISTORY_READ_MAX_LIMIT)
    if kinds:
        content_col = "content" if include_content else "'' AS content"
        sql = [
            "SELECT session_id::text, seq, kind, speaker, sender_label, source,"
            f" {content_col}, occurred_at, covers_upto_seq"
            " FROM " + MESSAGES_TABLE + " WHERE cid = %s"
        ]
        params: list[object] = [cid]
        if session_id is not None:
            sql.append("AND session_id = %s::uuid")
            params.append(session_id)
        if since is not None:
            sql.append("AND occurred_at >= %s")
            params.append(since)
        if until is not None:
            sql.append("AND occurred_at < %s")
            params.append(until)
        sql.append("AND kind = ANY(%s)")
        params.append(list(kinds))
        if after is not None:
            moment, cursor_session, cursor_seq = after
            sql.append("AND (occurred_at, session_id, seq) > (%s, %s::uuid, %s)")
            params.extend([moment, cursor_session, int(cursor_seq)])
        sql.append("ORDER BY occurred_at ASC, session_id ASC, seq ASC LIMIT %s")
        params.append(limit + 1)  # 多取一条，判断有没有下一页
        with bus_store_connect() as conn:
            rows = conn.execute(" ".join(sql), params).fetchall()
    else:
        rows = []
    has_more = len(rows) > limit
    rows = rows[:limit]
    messages: list[HistoryMessage] = [
        {
            "session_id": str(row[0]),
            "seq": int(row[1]),
            "kind": str(row[2]),
            "speaker": str(row[3]),
            "sender_label": str(row[4]),
            "source": dict(row[5] or {}),
            "content": str(row[6]),
            "occurred_at": row[7],
            "covers_upto_seq": int(row[8]) if row[8] is not None else None,
            "ref": f"{row[0]}:{row[1]}",
        }
        for row in rows
    ]
    next_cursor: HistoryCursor | None = None
    if has_more and messages:
        last = messages[-1]
        next_cursor = (last["occurred_at"], last["session_id"], last["seq"])
    return {"messages": messages, "next": next_cursor}


def latest_history_ref(cid: str) -> str | None:
    """该角色最新一条真实对话消息的 ref（`<session_id>:<seq>`）。

    给大会话聚类的代际标记用：ref 没变就说明没有新消息，不必重算。
    """
    with bus_store_connect() as conn:
        row = conn.execute(
            "SELECT session_id::text, seq FROM " + MESSAGES_TABLE + " WHERE cid = %s"
            " AND kind IN ('user', 'assistant')"
            " ORDER BY occurred_at DESC, session_id DESC, seq DESC LIMIT 1",
            (cid,),
        ).fetchone()
    return f"{row[0]}:{row[1]}" if row else None


# ---------- WebUI /history 的读服务（S10 T18） ----------

SESSION_PAGE_DEFAULT = 30
MESSAGE_PAGE_DEFAULT = 50
MESSAGE_PAGE_MAX = 200


def _tools_summary(raw: object) -> list[dict]:
    """工具小标签：只给名字与成败，**参数与结果永不出服务**（S6 §7）。"""
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        out.append({"name": str(item.get("name", "")), "ok": bool(item.get("ok", True))})
    return out


def _message_dict(row: tuple[Any, ...], *, include_tools: bool) -> HistoryMessage:
    """消息行 → 页面字典（思考链 / 工具参数一律不出）。"""
    data: HistoryMessage = {
        "session_id": str(row[0]),
        "seq": int(row[1]),
        "kind": str(row[2]),
        "speaker": str(row[3]),
        "sender_label": str(row[4]),
        "source": dict(row[5] or {}),
        "content": str(row[6]),
        "occurred_at": row[7],
        "covers_upto_seq": int(row[8]) if row[8] is not None else None,
        "tools": _tools_summary(row[9]) if include_tools else [],
    }
    return data


def list_sessions(
    cid: str, *, limit: int = SESSION_PAGE_DEFAULT, before: datetime.datetime | None = None
) -> SessionListPage:
    """`chat.sessions.list`：某角色的会话列表（最后活跃倒序，keyset 分页）。

    一行给页面要的字段：起止时间、消息数、涉及来源、状态（active 即「当前」）。
    """
    limit = max(1, min(int(limit), 100))
    sql = [
        "SELECT s.session_id::text, s.sources, s.started_at, s.last_active, s.turn_count,"
        " s.status,"
        " (SELECT count(*) FROM " + MESSAGES_TABLE + " m WHERE m.session_id = s.session_id)"
        " AS message_count"
        " FROM " + SESSIONS_TABLE + " s WHERE s.cid = %s"
    ]
    params: list[object] = [cid]
    if before is not None:
        sql.append("AND s.last_active < %s")
        params.append(before)
    sql.append("ORDER BY s.last_active DESC LIMIT %s")
    params.append(limit + 1)
    with bus_store_connect() as conn:
        rows = conn.execute(" ".join(sql), params).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    sessions: list[ChatSessionSummary] = [
        {
            "session_id": str(row[0]),
            "sources": list(row[1] or []),
            "started_at": row[2],
            "last_active": row[3],
            "turn_count": int(row[4] or 0),
            "status": str(row[5]),
            "message_count": int(row[6] or 0),
        }
        for row in rows
    ]
    # 游标取分页查询的最后一条（last_active 单调）；展示时当前会话置顶
    next_cursor = sessions[-1]["last_active"] if has_more and sessions else None
    sessions.sort(key=lambda s: (s["status"] == "active", s["last_active"]), reverse=True)
    return {"sessions": sessions, "next": next_cursor}


def session_messages(
    cid: str,
    session_id: str,
    *,
    before_seq: int | None = None,
    limit: int = MESSAGE_PAGE_DEFAULT,
    include_tools: bool = True,
    kinds: tuple[str, ...] = ("user", "assistant", "compact"),
) -> SessionMessagesPage:
    """`chat.history.session`：小会话消息（按 seq 倒序取一页，返回时正序）。

    `next` 是最早一条的 seq，页面向上滚动时原样传回 `before_seq`。
    """
    limit = max(1, min(int(limit), MESSAGE_PAGE_MAX))
    sql = [
        "SELECT session_id::text, seq, kind, speaker, sender_label, source, content,"
        " occurred_at, covers_upto_seq, tools"
        " FROM " + MESSAGES_TABLE + " WHERE cid = %s AND session_id = %s::uuid"
        " AND kind = ANY(%s)"
    ]
    params: list[object] = [cid, session_id, list(kinds)]
    if before_seq is not None:
        sql.append("AND seq < %s")
        params.append(int(before_seq))
    sql.append("ORDER BY seq DESC LIMIT %s")
    params.append(limit + 1)
    with bus_store_connect() as conn:
        rows = conn.execute(" ".join(sql), params).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    messages = [_message_dict(row, include_tools=include_tools) for row in reversed(rows)]
    return {"messages": messages, "next": messages[0]["seq"] if has_more and messages else None}


def recent_messages(
    cid: str,
    *,
    since: datetime.datetime | None = None,
    until: datetime.datetime | None = None,
    before: HistoryCursor | None = None,
    limit: int = MESSAGE_PAGE_DEFAULT,
    include_tools: bool = False,
    kinds: tuple[str, ...] = ("user", "assistant", "compact"),
) -> RecentMessagesPage:
    """`chat.history.recent`：大会话视图的跨会话消息（时间正序返回，默认停在段尾）。

    `next` 是最早一条的排序键 `(occurred_at, session_id, seq)`，向上滚动时原样传回。
    """
    limit = max(1, min(int(limit), MESSAGE_PAGE_MAX))
    sql = [
        "SELECT session_id::text, seq, kind, speaker, sender_label, source, content,"
        " occurred_at, covers_upto_seq, tools"
        " FROM " + MESSAGES_TABLE + " WHERE cid = %s AND kind = ANY(%s)"
    ]
    params: list[object] = [cid, list(kinds)]
    if since is not None:
        sql.append("AND occurred_at >= %s")
        params.append(since)
    if until is not None:
        sql.append("AND occurred_at < %s")
        params.append(until)
    if before is not None:
        sql.append("AND (occurred_at, session_id, seq) < (%s, %s::uuid, %s)")
        params.extend([before[0], before[1], int(before[2])])
    sql.append("ORDER BY occurred_at DESC, session_id DESC, seq DESC LIMIT %s")
    params.append(limit + 1)
    with bus_store_connect() as conn:
        rows = conn.execute(" ".join(sql), params).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    messages = [_message_dict(row, include_tools=include_tools) for row in reversed(rows)]
    next_cursor = None
    if has_more and messages:
        first = messages[0]
        next_cursor = (first["occurred_at"], first["session_id"], first["seq"])
    return {"messages": messages, "next": next_cursor}


def register() -> None:
    """注册 chat 的历史读服务（S10 T8b / T14 / T18；chat 在 `register()` 里 provide）。"""

    bus_chat_history_read.bind(read_history)
    bus_chat_history_latest.bind(latest_history_ref)
    bus_chat_sessions_list.bind(list_sessions)
    bus_chat_history_session.bind(session_messages)
    bus_chat_history_recent.bind(recent_messages)


# ---------- reindex 完整版（正向重放 + 反向补写 + 损坏检测） ----------


@dataclass
class ReindexResult:
    """reindex 结果统计（供 CLI 打印）。"""

    sessions_seen: int = 0
    rows_rebuilt: int = 0
    bad_lines: int = 0
    backfilled_events: int = 0


def _iter_jsonl_lines(session_dir: Path) -> Iterator[tuple[str, int, str]]:
    """按 part 顺序产出 (文件名, 行号, 行文本)；损坏检测交调用方。"""
    if not session_dir.is_dir():
        return
    for part in sorted(session_dir.glob("part-*.jsonl")):
        with part.open("r", encoding="utf-8") as handle:
            for line_no, line in enumerate(handle, start=1):
                yield part.name, line_no, line


def _read_session_events(session_dir: Path, result: ReindexResult) -> tuple[dict[int, dict], str]:
    """解析一个会话的全部 JSONL 事件；坏行跳过计数（损坏检测）。"""
    events: dict[int, dict] = {}
    cid = "unknown"
    for part_name, line_no, line in _iter_jsonl_lines(session_dir):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            envelope = json.loads(stripped)
            etype = envelope["type"]
            seq = int(envelope["seq"])
            payload = envelope.get("payload") or {}
            cid = str(envelope.get("cid", cid))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            result.bad_lines += 1
            logger.warning(f"JSONL 坏行跳过（{part_name}:{line_no}）：{exc}")
            continue
        slot = events.setdefault(seq, {"tools": []})
        if etype == "user":
            slot["user"] = payload.get("content", "")
        elif etype == "assistant":
            slot["assistant"] = payload.get("content", "")
            slot["reasoning_content"] = payload.get("reasoning_content")
        elif etype == "tool_call":
            slot["tools"].append(
                {"name": payload.get("name", ""), "result": payload.get("result", "")}
            )
    return events, cid


def _acquire_lock() -> IO[str] | None:
    """拿 <data>/state/instance.lock 的排他 flock；被占即拒绝（应用在跑）。

    S8 起转调 infra.instance_lock（serve 与 reindex 共用同一把锁与规则）；
    返回句柄对象以保持既有调用方（finally 里 close 释放）兼容。
    """
    fd = instance_lock.acquire()
    if fd is None:
        return None
    handle = instance_lock.held_handle(fd)
    if handle is None:
        return None
    return cast(IO[str], handle)


def reindex_forward(conn: PgConnection, *, session_id: str | None = None) -> ReindexResult:
    """正向：JSONL → PG。按 (session_id, seq) 重建消息行；会话行缺失则以 closed 兜底。"""
    result = ReindexResult()
    lock = _acquire_lock()
    if lock is None:
        raise ReindexLocked("instance.lock 被占用（应用可能在跑）；先停止应用再 reindex")
    try:
        root = sessions_root()
        dirs = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
        for session_dir in dirs:
            sid = session_dir.name
            if session_id is not None and sid != session_id:
                continue
            result.sessions_seen += 1
            events, event_cid = _read_session_events(session_dir, result)
            cid = _session_cid(conn, session_dir, event_cid)
            with conn.transaction():
                conn.execute("DELETE FROM " + MESSAGES_TABLE + " WHERE session_id = %s", (sid,))
                conn.execute(
                    "INSERT INTO " + SESSIONS_TABLE + " (session_id, cid, status)"
                    " VALUES (%s, %s, %s) ON CONFLICT (session_id) DO NOTHING",
                    (sid, cid, "closed"),
                )
                pending_tools: list[dict] = []
                for seq in sorted(events):
                    slot = events[seq]
                    if slot.get("tools"):
                        pending_tools = slot["tools"]  # 工具事件挂在其所属 user 的 seq 上
                    if "user" not in slot and "assistant" not in slot:
                        continue
                    kind = "user" if "user" in slot else "assistant"
                    content = slot.get(kind, "")
                    tools_value = (
                        json.dumps([{"name": t["name"], "ok": True} for t in pending_tools])
                        if kind == "assistant"
                        else None
                    )
                    conn.execute(
                        "INSERT INTO "
                        + MESSAGES_TABLE
                        + " (cid, session_id, seq, kind, speaker, content,"
                        " tools, reasoning_content, occurred_at)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, now())",
                        (
                            cid,
                            sid,
                            seq,
                            kind,
                            slot.get("speaker", "user" if kind == "user" else "aris"),
                            content,
                            tools_value,
                            slot.get("reasoning_content"),
                        ),
                    )
                    result.rows_rebuilt += 1
            conn.commit()
        return result
    finally:
        lock.close()


def _session_cid(conn: PgConnection, session_dir: Path, event_cid: str) -> str:
    """reindex 时的 cid 来源：会话行已有的沿用；否则取事件 envelope 里的 cid。"""
    row = conn.execute(
        "SELECT cid FROM " + SESSIONS_TABLE + " WHERE session_id = %s",
        (session_dir.name,),
    ).fetchone()
    return row[0] if row is not None else event_cid


def reindex_reverse(conn: PgConnection, *, session_id: str) -> ReindexResult:
    """反向：JSONL 落后于 PG 时，以 PG 为准把缺失消息补写回 JSONL（紧凑字段）。"""
    result = ReindexResult()
    lock = _acquire_lock()
    if lock is None:
        raise ReindexLocked("instance.lock 被占用（应用可能在跑）；先停止应用再 reindex")
    try:
        session_dir = sessions_root() / session_id
        known: set[int] = set()
        for _, _, line in _iter_jsonl_lines(
            session_dir,
        ):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                envelope = json.loads(stripped)
                known.add(int(envelope["seq"]))
            except json.JSONDecodeError, KeyError, TypeError, ValueError:
                result.bad_lines += 1
        rows = conn.execute(
            (
                "SELECT seq, kind, content, speaker, occurred_at FROM "
                + MESSAGES_TABLE
                + " WHERE session_id = %s ORDER BY seq ASC"
            ),
            (session_id,),
        ).fetchall()
        cid = "unknown"
        cid_row = conn.execute(
            "SELECT cid FROM " + SESSIONS_TABLE + " WHERE session_id = %s",
            (session_id,),
        ).fetchone()
        if cid_row is not None:
            cid = cid_row[0]
        missing = [row for row in rows if row[0] not in known]
        if not missing:
            return result
        events = [
            (
                row[1],
                row[0],
                {"content": row[2], "speaker": row[3], "backfilled": True},
            )
            for row in missing
        ]
        append_events(session_id, cid, events, now=datetime.datetime.now())
        result.backfilled_events = len(events)
        return result
    finally:
        lock.close()


def session_ids_on_disk() -> list[str]:
    """磁盘上留档的会话 id 清单（CLI 用）。"""
    root = sessions_root()
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())


def reindex_maintenance(session_id: str | None = None) -> str:
    """维护入口：正向重放（全部或指定会话）+ 反向补写；返回报告文本。"""

    from ..i18n import t

    with bus_store_connect() as conn:
        result = reindex_forward(conn, session_id=session_id)
        if session_id is None:
            known = conn.execute("SELECT session_id::text FROM " + SESSIONS_TABLE).fetchall()
            for (sid,) in known:
                result.backfilled_events += reindex_reverse(conn, session_id=sid).backfilled_events
        else:
            result.backfilled_events += reindex_reverse(
                conn, session_id=session_id
            ).backfilled_events
    return t(
        "cli.chat.reindex.done",
        sessions=result.sessions_seen,
        rows=result.rows_rebuilt,
        bad=result.bad_lines,
        backfilled=result.backfilled_events,
    )
