"""S10 T6：lite 后端（SQLite + FTS5）。

守的是「两后端语义一致」这条契约要求：同一套调用在 lite 上得到同样的结果形状，
只有检索手段不同（无向量、走 FTS5）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from aris.memory.backends.base import ChunkRow, ConversationRow, EntityRow, EntryRow, FactRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.library import upgrade
from aris.memory.migrations import MigrationContext

NOW = datetime(2026, 12, 9, 0, 30, tzinfo=UTC)


@pytest.fixture
def db(tmp_path):
    """一个迁移到最新的 lite 库。"""
    backend = LiteBackend(tmp_path / "mem.sqlite")
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.commit()
    yield backend
    backend.close()


def _entry(cid: str = "c1", **kw) -> EntryRow:
    base = {
        "entry_id": str(uuid.uuid4()),
        "cid": cid,
        "preset": "mid",
        "kind": "event",
        "content": "把预算改成五万",
        "occurred_from": NOW,
        "occurred_from_tz": "Asia/Shanghai",
        "occurred_from_off": 28800,
        "schema_version": "v1",
    }
    base.update(kw)
    return EntryRow(**base)


# ---------------------------------------------------------------- 条目


def test_insert_and_fetch_entries(db) -> None:
    ids = db.insert_entries([_entry(), _entry(content="另一件事")])
    assert len(ids) == 2
    rows = db.fetch_entries("c1")
    assert len(rows) == 2
    assert {r.entry_id for r in rows} == set(ids)


def test_timezone_columns_roundtrip(db) -> None:
    """lite 存 ISO8601（自带偏移），回读必须还是 aware datetime，偏移要能还原。

    lite **不单独存 `_off` 列**：ISO8601 字符串本身带偏移，从时间推导即可。
    存两遍同一件事就会漂移（PG 侧必须存，因为 `timestamptz` 会把偏移丢掉）。
    """
    # 用带 +08:00 的时刻，才能验证偏移真的被保留
    tz_now = NOW.astimezone(timezone(timedelta(hours=8)))
    entry_id = db.insert_entries([_entry(occurred_from=tz_now)])[0]
    row = db.get_entry("c1", entry_id)
    assert row is not None
    assert row.occurred_from.tzinfo is not None
    assert row.occurred_from == tz_now
    assert row.occurred_from_tz == "Asia/Shanghai"
    assert row.occurred_from_off == 8 * 3600


def test_fetch_filters_by_kind_and_window(db) -> None:
    db.insert_entries(
        [
            _entry(kind="event"),
            _entry(kind="fortnightly_journal"),
            _entry(occurred_from=NOW - timedelta(days=30)),
        ]
    )
    assert len(db.fetch_entries("c1", kinds=("event",))) == 2
    assert len(db.fetch_entries("c1", since=NOW - timedelta(days=1))) == 2


def test_entries_are_partitioned_by_cid(db) -> None:
    db.insert_entries([_entry(cid="c1"), _entry(cid="c2")])
    assert len(db.fetch_entries("c1")) == 1
    assert len(db.fetch_entries("c2")) == 1


def test_soft_delete_hides_from_fetch(db) -> None:
    entry_id = db.insert_entries([_entry()])[0]
    assert db.soft_delete_entry("c1", entry_id, NOW)
    assert db.fetch_entries("c1") == []
    assert db.fetch_entries("c1", include_deleted=True) != []


def test_patch_entry_only_allowed_fields(db) -> None:
    entry_id = db.insert_entries([_entry()])[0]
    assert db.patch_entry("c1", entry_id, weight=2048, preset="core")
    row = db.get_entry("c1", entry_id)
    assert row.weight == 2048 and row.preset == "core"
    # 不允许改 id / cid
    assert not db.patch_entry("c1", entry_id, entry_id="hack")


# ---------------------------------------------------------------- 命中


def test_record_hits_bumps_count_but_not_weight(db) -> None:
    """命中只续命：`hit_count` 涨、`weight` **一个字都不改**（契约 §4.3）。"""
    entry_id = db.insert_entries([_entry()])[0]
    before = db.get_entry("c1", entry_id)
    db.record_hits("c1", [entry_id], NOW)
    after = db.get_entry("c1", entry_id)
    assert after.hit_count == before.hit_count + 1
    assert after.weight == before.weight


def test_distinct_hit_days_counts_unique_days(db) -> None:
    entry_id = db.insert_entries([_entry()])[0]
    # 同一天命中三次 + 另一天一次 = 2 个不同自然日
    db.record_hits("c1", [entry_id], NOW)
    db.record_hits("c1", [entry_id], NOW + timedelta(hours=1))
    db.record_hits("c1", [entry_id], NOW + timedelta(hours=2))
    db.record_hits("c1", [entry_id], NOW + timedelta(days=1))
    days = db.distinct_hit_days(
        "c1", entry_id, since=NOW - timedelta(days=7), until=NOW + timedelta(days=7)
    )
    assert days == 2


def test_promote_changes_preset_and_weight(db) -> None:
    entry_id = db.insert_entries([_entry(preset="mid", weight=128)])[0]
    assert db.promote_entry("c1", entry_id, preset="long", weight=256)
    row = db.get_entry("c1", entry_id)
    assert row.preset == "long" and row.weight == 256


# ---------------------------------------------------------------- 实体与事实


def _entity(cid: str = "c1", **kw) -> EntityRow:
    base = {"entity_id": str(uuid.uuid4()), "cid": cid, "type": "person", "name": "老张"}
    base.update(kw)
    return EntityRow(**base)


def test_owner_uniqueness_enforced_by_sqlite(db) -> None:
    """「主人至多一个」由**部分唯一索引**保证（SQLite 也支持），不靠应用层。"""
    import sqlite3

    db.upsert_entity(_entity(name="甲", is_owner=True))
    with pytest.raises(sqlite3.IntegrityError):
        db.upsert_entity(_entity(name="乙", is_owner=True))


def test_find_entity_by_alias(db) -> None:
    """lite 没有向量，`aliases` 精确匹配是唯一手段（契约 §13）。"""
    db.upsert_entity(_entity(name="老张", aliases=["张哥", "小张"]))
    found = db.find_entities_by_name("c1", "张哥")
    assert len(found) == 1 and found[0].name == "老张"


def test_card_existence_is_computed_not_stored(db) -> None:
    """「有没有卡」现算：只有身份时不算有卡；有事实才算（契约 §5.4）。"""
    entity = _entity()
    db.upsert_entity(entity)
    assert db.list_entities("c1", with_card_only=True) == []
    db.insert_fact(
        FactRow(
            fact_id=str(uuid.uuid4()),
            cid="c1",
            subject_id=entity.entity_id,
            predicate="lives_in",
            confidence=0.9,
            source_kind="stated",
            weight=1024,
            valid_from=NOW,
            object_literal="上海",
        )
    )
    assert len(db.list_entities("c1", with_card_only=True)) == 1


def test_active_facts_excludes_superseded(db) -> None:
    entity = _entity()
    db.upsert_entity(entity)
    fact = FactRow(
        fact_id=str(uuid.uuid4()),
        cid="c1",
        subject_id=entity.entity_id,
        predicate="lives_in",
        confidence=0.9,
        source_kind="stated",
        weight=1024,
        valid_from=NOW,
        object_literal="上海",
    )
    fact_id = db.insert_fact(fact)
    assert len(db.active_facts("c1")) == 1
    db.supersede_fact("c1", fact_id, when=NOW)
    assert db.active_facts("c1") == []


def test_supersede_does_not_touch_valid_to(db) -> None:
    """`valid_to` 是世界时间，标 superseded 时**绝不能拿 now() 填它**（契约 §5.1）。"""
    entity = _entity()
    db.upsert_entity(entity)
    fact = FactRow(
        fact_id=str(uuid.uuid4()),
        cid="c1",
        subject_id=entity.entity_id,
        predicate="lives_in",
        confidence=0.9,
        source_kind="stated",
        weight=1024,
        valid_from=NOW,
        object_literal="上海",
    )
    fact_id = db.insert_fact(fact)
    db.supersede_fact("c1", fact_id, when=NOW)
    row = db._conn.execute(
        "SELECT valid_to, superseded_at FROM memory_facts WHERE fact_id = ?", (fact_id,)
    ).fetchone()
    assert row["valid_to"] is None
    assert row["superseded_at"] is not None


# ---------------------------------------------------------------- 语义块与检索


def _chunk(content: str, cid: str = "c1") -> ChunkRow:
    return ChunkRow(
        chunk_id=str(uuid.uuid4()),
        cid=cid,
        content=content,
        message_from=NOW,
        message_count=3,
    )


def test_vector_search_not_supported(db) -> None:
    """lite **没有向量检索**——调用方要能接住 `NotImplementedError` 退回关键词。"""
    with pytest.raises(NotImplementedError):
        db.search_chunks_by_vector("c1", [0.1] * 384)


def test_keyword_search_finds_chinese_substring(db) -> None:
    """中文**连续的** 3 字以上子串能被 trigram 命中。

    注意 trigram 是按 3 字符滑窗切分的：它只能命中**连续子串**。
    「季度预算」在「这个季度的预算安排」里并不连续（中间有个「的」），
    所以查不到是**正确行为**，不是缺陷——真实检索里由上层的中文分词 / 多词查询负责。
    """
    db.insert_chunks([_chunk("我们今天讨论了这个季度的预算安排")])
    db._conn.commit()
    assert len(db.search_chunks_by_keyword("c1", "预算安排")) == 1
    assert len(db.search_chunks_by_keyword("c1", "季度的预算")) == 1
    # 不连续的多词：trigram 不命中（上层会拆词后分别查）
    assert db.search_chunks_by_keyword("c1", "季度预算") == []


def test_short_query_falls_back_to_like(db) -> None:
    """1~2 字短词 trigram 查不到，必须回退 LIKE（契约 §13）。"""
    db.insert_chunks([_chunk("老张今天来了")])
    db._conn.commit()
    hits = db.search_chunks_by_keyword("c1", "老张")
    assert len(hits) == 1


def test_keyword_search_does_not_leak_across_cid(db) -> None:
    db.insert_chunks([_chunk("季度预算讨论", cid="c1"), _chunk("季度预算讨论", cid="c2")])
    db._conn.commit()
    assert len(db.search_chunks_by_keyword("c1", "季度预算")) == 1


# ---------------------------------------------------------------- 会话


def test_session_upsert_is_idempotent(db) -> None:
    db.upsert_session("c1", "s1", source="matrix", started_at=NOW, last_active=NOW, message_count=1)
    db.upsert_session("c1", "s1", source="matrix", started_at=NOW, last_active=NOW, message_count=9)
    rows = db._conn.execute(
        "SELECT message_count FROM memory_sessions WHERE cid = ? AND session_id = ?",
        ("c1", "s1"),
    ).fetchall()
    assert len(rows) == 1 and rows[0][0] == 9


def test_replace_conversations_is_idempotent(db) -> None:
    conv = ConversationRow(
        conversation_id=str(uuid.uuid4()),
        cid="c1",
        started_at=NOW - timedelta(hours=2),
        ended_at=NOW,
        message_count=10,
    )
    assert db.replace_conversations("c1", [conv], computed_at=NOW) == 1
    assert db.replace_conversations("c1", [conv], computed_at=NOW) == 1
    assert len(db.list_conversations("c1")) == 1


# ---------------------------------------------------------------- 身份


def test_identity_roundtrip_and_nickname_history(db) -> None:
    entity = _entity()
    db.upsert_entity(entity)
    db.link_identity(
        "c1",
        entity.entity_id,
        platform="matrix",
        user_id="@zs:matrix.org",
        nickname="小明",
        seen_at=NOW,
    )
    resolved = db.resolve_identity("c1", platform="matrix", user_id="@zs:matrix.org")
    assert resolved == entity.entity_id
    db.link_identity(
        "c1",
        entity.entity_id,
        platform="matrix",
        user_id="@zs:matrix.org",
        nickname="阿明",
        seen_at=NOW + timedelta(days=1),
    )
    row = db._conn.execute(
        "SELECT nickname_history FROM memory_identities"
        " WHERE cid = ? AND platform = ? AND user_id = ?",
        ("c1", "matrix", "@zs:matrix.org"),
    ).fetchone()
    import json

    history = json.loads(row[0])
    assert [h["name"] for h in history] == ["小明", "阿明"]


def test_resolve_unknown_identity_returns_none(db) -> None:
    """解析不到返回 `None`——**不按 last_seen 兜底**（那会把人记错）。"""
    assert db.resolve_identity("c1", platform="matrix", user_id="@nobody:matrix.org") is None


def test_connection_usable_from_worker_thread(db) -> None:
    """工具在 worker 线程执行：缓存的后端连接不能因线程不同而报错。"""
    import threading

    db.insert_entries([_entry()])
    db._conn.commit()
    seen: dict = {}

    def work() -> None:
        try:
            seen["rows"] = len(db.fetch_entries("c1"))
        except Exception as exc:  # noqa: BLE001
            seen["error"] = exc

    worker = threading.Thread(target=work)
    worker.start()
    worker.join()
    assert "error" not in seen, seen
    assert seen["rows"] == 1
