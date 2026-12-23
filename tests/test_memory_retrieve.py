"""S10 T7：检索五步（recall/retrieve.py）。

守的是契约的四条：候选分路、RRF、重排（带 w_eff / raw 不带）、MMR 去重。
lite 无向量时自动降级关键词；full 的 entries 关键词走 jieba+tsvector。
真实命中写库不在这里——retrieve 只读，hit 归工具 / 服务用例（见 MEMORY §4.3）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from aris.memory.backends.base import ChunkRow, EntryRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.library import upgrade
from aris.memory.migrations import MigrationContext
from aris.memory.recall.retrieve import retrieve

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


@pytest.fixture
def lite_db(tmp_path):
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
        "content": "预算改成五万",
        "occurred_from": NOW,
        "occurred_from_tz": "Asia/Shanghai",
        "occurred_from_off": 28800,
        "schema_version": "v1",
        "last_reinforced_at": NOW,
    }
    base.update(kw)
    return EntryRow(**base)


def _chunk(cid: str = "c1", **kw) -> ChunkRow:
    base = {
        "chunk_id": str(uuid.uuid4()),
        "cid": cid,
        "content": "季度预算安排",
        "message_from": NOW,
        "message_to": NOW + timedelta(minutes=5),
    }
    base.update(kw)
    return ChunkRow(**base)


# ---------------------------------------------------------------- refined


def test_refined_keyword_retrieves_events_and_summaries(lite_db) -> None:
    """关键词通路同时覆盖事件与两周记（lite 无向量时事件只能靠它）。

    lite 用 FTS5 trigram，只能命中连续子串，所以这里用“预算安排”
    （在正文里连续出现）而不是“季度预算”（中间隔着「的」）。
    """
    lite_db.insert_entries(
        [
            _entry(kind="fortnightly_journal", content="季度预算安排已经落定"),
            _entry(kind="event", content="预算安排改成五万"),
            _entry(kind="event", content="午饭吃了面"),
        ]
    )
    lite_db._conn.commit()
    items = retrieve(lite_db, "c1", "预算安排", scope="refined", now=NOW, limit=5)
    kinds = [item.kind for item in items]
    assert "fortnightly_journal" in kinds
    assert "event" in kinds
    assert all(item.w_eff is not None for item in items)


def test_refined_excludes_sealed_hidden_and_vanished(lite_db) -> None:
    """sealed/hidden 不进 refined；已消失（w_eff<8）的事件也不进。"""
    lite_db.insert_entries(
        [
            _entry(kind="fortnightly_journal", content="季度预算总结", visibility="sealed"),
            _entry(kind="fortnightly_journal", content="季度预算总结", visibility="hidden"),
            _entry(
                kind="fortnightly_journal",
                content="季度预算总结",
                preset="mid",
                weight=128,
                last_reinforced_at=NOW - timedelta(days=365),
            ),
        ]
    )
    lite_db._conn.commit()
    assert retrieve(lite_db, "c1", "季度预算总结", scope="refined", now=NOW) == []


def test_refined_private_is_retrievable(lite_db) -> None:
    """private 不进自动注入，但主动检索仍可查（契约 §4.4）。"""
    lite_db.insert_entries(
        [_entry(kind="fortnightly_journal", content="季度预算总结", visibility="private")]
    )
    lite_db._conn.commit()
    items = retrieve(lite_db, "c1", "季度预算总结", scope="refined", now=NOW)
    assert len(items) == 1
    assert items[0].kind == "fortnightly_journal"


def test_refined_fortnightly_switch_gates_keyword_route(lite_db) -> None:
    """两周记总开关关掉时，refined 通路不再命中两周记（MEMORY §6.1 / §9.3）。"""
    lite_db.insert_entries([_entry(kind="fortnightly_journal", content="季度预算安排已经落定")])
    lite_db._conn.commit()
    assert retrieve(lite_db, "c1", "预算安排", scope="refined", now=NOW)
    assert (
        retrieve(lite_db, "c1", "预算安排", scope="refined", now=NOW, fortnightly_enabled=False)
        == []
    )


def test_naive_now_is_accepted(lite_db) -> None:
    """调用方给 naive now（chat 就是这样）时按本地时区解释，不和库里的 aware 时间相减报错。"""
    lite_db.insert_entries([_entry(kind="fortnightly_journal", content="季度预算总结")])
    lite_db._conn.commit()
    items = retrieve(lite_db, "c1", "季度预算总结", scope="refined", now=datetime.now())
    assert len(items) == 1


def test_refined_time_filter(lite_db) -> None:
    """time_from/time_to 按 occurred_from 过滤（工具承诺的「查某段时间」）。"""
    lite_db.insert_entries(
        [
            _entry(
                kind="fortnightly_journal",
                content="季度预算回放",
                occurred_from=NOW - timedelta(days=30),
                last_reinforced_at=NOW,
            ),
        ]
    )
    lite_db._conn.commit()
    recent = retrieve(
        lite_db, "c1", "季度预算回放", scope="refined", now=NOW, since=NOW - timedelta(days=1)
    )
    assert recent == []
    wide = retrieve(
        lite_db, "c1", "季度预算回放", scope="refined", now=NOW, since=NOW - timedelta(days=31)
    )
    assert len(wide) == 1


# ---------------------------------------------------------------- raw


def test_raw_keyword_retrieves_and_no_w_eff(lite_db) -> None:
    """raw 是原文档案检索：命中不给 w_eff，也不写 hit（retrieve 只读）。"""
    lite_db.insert_chunks([_chunk(content="我们讨论了季度预算安排")])
    lite_db._conn.commit()
    items = retrieve(lite_db, "c1", "季度预算", scope="raw", now=NOW, limit=5)
    assert len(items) == 1
    assert items[0].kind == "raw"
    assert items[0].w_eff is None


def test_raw_time_overlap_includes_spanning_chunk(lite_db) -> None:
    """原文块是一段时间：与请求时段有交集就召回，不只看 message_from。"""
    start = NOW - timedelta(hours=2)
    lite_db.insert_chunks([_chunk(message_from=start, message_to=NOW + timedelta(hours=2))])
    lite_db._conn.commit()
    items = retrieve(
        lite_db,
        "c1",
        "季度预算",
        scope="raw",
        now=NOW,
        since=NOW - timedelta(minutes=1),
        until=NOW + timedelta(minutes=1),
    )
    assert len(items) == 1


def test_raw_excludes_out_of_range(lite_db) -> None:
    late = NOW + timedelta(days=2)
    lite_db.insert_chunks([_chunk(message_from=late, message_to=late + timedelta(minutes=5))])
    lite_db._conn.commit()
    assert retrieve(lite_db, "c1", "季度预算", scope="raw", now=NOW, until=NOW) == []


def test_raw_deduplicates_near_duplicates(lite_db) -> None:
    """MMR 把近重复压下去：两块几乎一样时只返回一个。"""
    lite_db.insert_chunks(
        [
            _chunk(content="季度预算安排已经落定"),
            _chunk(content="季度预算安排已经落定，细节待确认"),
            _chunk(content="今天天气晴朗适合散步"),
        ]
    )
    lite_db._conn.commit()
    items = retrieve(lite_db, "c1", "季度预算", scope="raw", now=NOW, limit=2)
    assert len(items) == 2


# ---------------------------------------------------------------- 降级


def test_lite_vector_query_degrades_to_keyword(lite_db) -> None:
    """lite 收到 query_vector 也不报错：向量通路抛 NotImplementedError 后退回关键词。"""
    lite_db.insert_chunks([_chunk(content="季度预算安排")])
    lite_db._conn.commit()
    items = retrieve(lite_db, "c1", "季度预算", scope="raw", query_vector=[0.1] * 384, now=NOW)
    assert len(items) == 1


def test_unknown_scope_rejected(lite_db) -> None:
    with pytest.raises(ValueError):
        retrieve(lite_db, "c1", "x", scope="bogus")


def test_empty_query_returns_empty(lite_db) -> None:
    lite_db.insert_chunks([_chunk()])
    lite_db._conn.commit()
    assert retrieve(lite_db, "c1", "", scope="raw", now=NOW) == []


# ---------------------------------------------------------------- full（真 PG）


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def full_db():
    if not _pg_available():
        pytest.skip("PostgreSQL 未运行（先 aris db start）")
    from aris.memory.backends.full import FullBackend
    from aris.memory.library import layout
    from aris.store.db import connect

    conn = connect()
    schema = layout.schema_name(str(uuid.uuid4()))
    conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    conn.commit()
    try:
        upgrade.run(conn, MigrationContext(backend="full", embedding_dim=384, schema=schema))
        conn.commit()
        yield FullBackend(conn, schema)
    finally:
        conn.rollback()
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.commit()
        conn.close()


@pytest.mark.pg
def test_full_refined_keyword_uses_jieba(full_db) -> None:
    """full entries 关键词走 jieba+tsvector：不连续的词也能命中（lite trigram 做不到）。"""
    full_db.insert_entries(
        [
            EntryRow(
                entry_id="",
                cid="c1",
                preset="mid",
                kind="fortnightly_journal",
                content="我们今天讨论了这个季度的预算安排",
                occurred_from=NOW,
                occurred_from_tz="Asia/Shanghai",
                occurred_from_off=28800,
                schema_version="v1",
                last_reinforced_at=NOW,
            ),
        ]
    )
    full_db._conn.commit()
    items = retrieve(full_db, "c1", "季度 预算", scope="refined", now=NOW)
    assert len(items) == 1
    assert items[0].w_eff is not None


@pytest.mark.pg
def test_full_raw_vector_and_keyword(full_db) -> None:
    """full raw：向量与关键词都召回时 RRF 融合并去重，只返回一条。"""
    vec = tuple([0.9] * 384)
    full_db.insert_chunks(
        [
            ChunkRow(
                chunk_id="", cid="c1", content="季度预算安排", message_from=NOW, embedding=vec
            ),
        ]
    )
    full_db._conn.commit()
    items = retrieve(
        full_db, "c1", "季度预算", scope="raw", query_vector=list(vec), now=NOW, limit=5
    )
    assert len(items) == 1
    assert items[0].kind == "raw"
    assert items[0].sim is not None


@pytest.mark.pg
def test_full_entries_vector_search(full_db) -> None:
    """full refined 事件向量通路：seeded embedding 能被召回。"""
    vec = tuple([0.9] * 384)
    full_db.insert_entries(
        [
            EntryRow(
                entry_id="",
                cid="c1",
                preset="mid",
                kind="event",
                content="季度预算改动",
                occurred_from=NOW,
                occurred_from_tz="Asia/Shanghai",
                occurred_from_off=28800,
                schema_version="v1",
                last_reinforced_at=NOW,
                embedding=vec,
            ),
        ]
    )
    full_db._conn.commit()
    from aris.store.vector import ensure_index

    ensure_index(full_db._conn, "memory_entries", schema=full_db.schema)
    full_db._conn.commit()
    items = retrieve(full_db, "c1", "季度预算", scope="refined", query_vector=list(vec), now=NOW)
    assert any(item.kind == "event" for item in items)
