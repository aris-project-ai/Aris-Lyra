"""S10 T5：full 后端（PG + pgvector）——PG 未运行自动跳过。

守的是：

- **schema 隔离**：表只建在目标 schema，`public` 里不该有记忆表；
- 向量检索真的可用（HNSW），lite 那边是 `NotImplementedError`；
- 关键词检索走 `pg_trgm`，不裸 `LIKE` 全表扫；
- 时间存 `timestamptz`（UTC），偏移与 IANA 名另存；
- 与 lite **语义一致**：同一套调用得到一样的行形状与行为。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from aris.memory.backends.base import ChunkRow, EntityRow, EntryRow, FactRow
from aris.memory.backends.full import FullBackend
from aris.memory.library import layout, upgrade
from aris.memory.migrations import MigrationContext

NOW = datetime(2026, 12, 9, 0, 30, tzinfo=UTC)


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _pg_available(), reason="PostgreSQL 未运行（先 aris db start）")


@pytest.fixture
def db():
    """在临时 schema 里建一个完整的记忆库，用完整个 schema 删掉。"""
    from aris.store.db import connect

    conn = connect()
    schema = layout.schema_name(str(uuid.uuid4()))
    conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    conn.commit()
    try:
        upgrade.run(conn, MigrationContext(backend="full", embedding_dim=384, schema=schema))
        conn.commit()
        backend = FullBackend(conn, schema)
        yield backend
    finally:
        conn.rollback()
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.commit()
        conn.close()


def _entry(cid: str = "c1", **kw) -> EntryRow:
    base = {
        "entry_id": "",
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


def test_tables_live_in_target_schema(db) -> None:
    """**记忆表一张都不该在 `public`**（这是 2026-12-08 那个缺陷的回归守卫）。"""
    rows = db._conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
        ("public",),
    ).fetchall()
    leaked = {r[0] for r in rows if r[0].startswith("memory_")}
    assert leaked == set(), f"记忆表建错地方了：{leaked}"


def test_insert_and_fetch_entries(db) -> None:
    ids = db.insert_entries([_entry(), _entry(content="另一件事")])
    db._conn.commit()
    assert len(ids) == 2
    rows = db.fetch_entries("c1")
    assert {r.entry_id for r in rows} == set(ids)


def test_timezone_columns_preserved(db) -> None:
    """`timestamptz` 只存 UTC，所以 IANA 名与偏移**必须另存**才有意义。"""
    tz_now = NOW.astimezone(timezone(timedelta(hours=8)))
    entry_id = db.insert_entries([_entry(occurred_from=tz_now)])[0]
    db._conn.commit()
    row = db.get_entry("c1", entry_id)
    assert row.occurred_from_tz == "Asia/Shanghai"
    assert row.occurred_from_off == 8 * 3600
    assert row.occurred_from == tz_now


def test_record_hits_does_not_change_weight(db) -> None:
    entry_id = db.insert_entries([_entry()])[0]
    db._conn.commit()
    before = db.get_entry("c1", entry_id)
    db.record_hits("c1", [entry_id], NOW)
    db._conn.commit()
    after = db.get_entry("c1", entry_id)
    assert after.hit_count == before.hit_count + 1
    assert after.weight == before.weight


def test_distinct_hit_days(db) -> None:
    entry_id = db.insert_entries([_entry()])[0]
    db._conn.commit()
    db.record_hits("c1", [entry_id], NOW)
    db.record_hits("c1", [entry_id], NOW + timedelta(days=1))
    db.record_hits("c1", [entry_id], NOW + timedelta(days=2))
    db._conn.commit()
    days = db.distinct_hit_days(
        "c1", entry_id, since=NOW - timedelta(days=7), until=NOW + timedelta(days=7)
    )
    assert days == 3


def test_owner_uniqueness_enforced(db) -> None:
    entity_id = db.upsert_entity(
        EntityRow(entity_id="", cid="c1", type="person", name="甲", is_owner=True)
    )
    db._conn.commit()
    with pytest.raises(Exception) as excinfo:
        db.upsert_entity(EntityRow(entity_id="", cid="c1", type="person", name="乙", is_owner=True))
        db._conn.commit()
    db._conn.rollback()
    assert "unique" in str(excinfo.value).lower()
    assert entity_id


def test_card_existence_is_computed(db) -> None:
    entity_id = db.upsert_entity(EntityRow(entity_id="", cid="c1", type="person", name="老张"))
    db._conn.commit()
    assert db.list_entities("c1", with_card_only=True) == []
    db.insert_fact(
        FactRow(
            fact_id="",
            cid="c1",
            subject_id=entity_id,
            predicate="lives_in",
            confidence=0.9,
            source_kind="stated",
            weight=1024,
            valid_from=NOW,
            object_literal="上海",
        )
    )
    db._conn.commit()
    assert len(db.list_entities("c1", with_card_only=True)) == 1


def test_supersede_leaves_valid_to_null(db) -> None:
    """`valid_to` 是世界时间，标 superseded 时**绝不能拿 now() 填它**。"""
    entity_id = db.upsert_entity(EntityRow(entity_id="", cid="c1", type="person", name="老张"))
    fact_id = db.insert_fact(
        FactRow(
            fact_id="",
            cid="c1",
            subject_id=entity_id,
            predicate="lives_in",
            confidence=0.9,
            source_kind="stated",
            weight=1024,
            valid_from=NOW,
            object_literal="上海",
        )
    )
    db._conn.commit()
    db.supersede_fact("c1", fact_id, when=NOW)
    db._conn.commit()
    row = db._conn.execute(
        f"SELECT valid_to, superseded_at FROM {db._t('memory_facts')} WHERE fact_id = %s",
        (fact_id,),
    ).fetchone()
    assert row[0] is None
    assert row[1] is not None


def test_vector_search_works(db) -> None:
    """full **有**向量检索（lite 那边是 NotImplementedError）。"""
    from aris.store.vector import ensure_index

    chunk_ids = db.insert_chunks(
        [
            ChunkRow(
                chunk_id="",
                cid="c1",
                content="讨论季度预算",
                message_from=NOW,
            ),
            ChunkRow(
                chunk_id="",
                cid="c1",
                content="聊了下天气",
                message_from=NOW,
            ),
        ]
    )
    db._conn.commit()
    assert len(chunk_ids) == 2
    # 写入向量（384 维：一个明显偏向前者的向量）
    vector_a = [0.9] * 384
    vector_b = [-0.9] * 384
    db._conn.execute(
        f"UPDATE {db._t('memory_chunks')} SET embedding = %s::vector, embedding_model = 'test'"
        " WHERE chunk_id = %s",
        ("[" + ",".join(str(v) for v in vector_a) + "]", chunk_ids[0]),
    )
    db._conn.execute(
        f"UPDATE {db._t('memory_chunks')} SET embedding = %s::vector, embedding_model = 'test'"
        " WHERE chunk_id = %s",
        ("[" + ",".join(str(v) for v in vector_b) + "]", chunk_ids[1]),
    )
    ensure_index(db._conn, "memory_chunks", schema=db.schema)
    db._conn.commit()
    hits = db.search_chunks_by_vector("c1", vector_a, limit=2)
    assert len(hits) == 2
    assert hits[0][0].chunk_id == chunk_ids[0], "最近的应该是向量相同的那条"


def test_keyword_search_matches_chinese_words(db) -> None:
    """**jieba 分词 + tsvector**：能命中不连续的词（`季度` 与 `预算` 之间隔着「的」）。

    这是 lite 的 FTS5 trigram 做不到的——lite 只认连续 3 字子串。
    full 用分词，所以更准。
    """
    db.insert_chunks(
        [
            ChunkRow(
                chunk_id="",
                cid="c1",
                content="我们今天讨论了这个季度的预算安排",
                message_from=NOW,
            )
        ]
    )
    db._conn.commit()
    hits = db.search_chunks_by_keyword("c1", "季度 预算")
    assert len(hits) == 1
    # 完全不相干的查询不该命中
    assert db.search_chunks_by_keyword("c1", "天气预报") == []


def test_keyword_search_ignores_stopwords_only(db) -> None:
    """整句都是停用词时返回空（没有有效的关键词通路）。"""
    db.insert_chunks([ChunkRow(chunk_id="", cid="c1", content="今天天气不错", message_from=NOW)])
    db._conn.commit()
    assert db.search_chunks_by_keyword("c1", "的了是") == []


def test_identity_and_nickname_history(db) -> None:
    entity_id = db.upsert_entity(EntityRow(entity_id="", cid="c1", type="person", name="小明"))
    db._conn.commit()
    db.link_identity(
        "c1",
        entity_id,
        platform="matrix",
        user_id="@zs:matrix.org",
        nickname="小明",
        seen_at=NOW,
    )
    db._conn.commit()
    assert db.resolve_identity("c1", platform="matrix", user_id="@zs:matrix.org") == entity_id
    db.link_identity(
        "c1",
        entity_id,
        platform="matrix",
        user_id="@zs:matrix.org",
        nickname="阿明",
        seen_at=NOW + timedelta(days=1),
    )
    db._conn.commit()
    row = db._conn.execute(
        f"SELECT nickname_history FROM {db._t('memory_identities')}"
        " WHERE cid = %s AND platform = %s AND user_id = %s",
        ("c1", "matrix", "@zs:matrix.org"),
    ).fetchone()
    names = [h["name"] for h in row[0]]
    assert names == ["小明", "阿明"]


def test_resolve_unknown_identity_returns_none(db) -> None:
    """解析不到返回 None——**不按 last_seen 兜底**。"""
    assert db.resolve_identity("c1", platform="matrix", user_id="@nobody:matrix.org") is None


def test_entries_partitioned_by_cid(db) -> None:
    db.insert_entries([_entry(cid="c1"), _entry(cid="c2")])
    db._conn.commit()
    assert len(db.fetch_entries("c1")) == 1
    assert len(db.fetch_entries("c2")) == 1
