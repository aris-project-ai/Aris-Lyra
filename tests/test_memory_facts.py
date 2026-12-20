"""S10 T12：事实写入 / 更正与人物卡编辑（facts/writer.py、tools.py）。

守的契约（`MEMORY.md` §5.1 / §5.2 / §5.4 / §7.2）：

- 单值谓词新值覆盖旧值（旧行 superseded，不填 valid_to）；
- 多值并存；同一对象再次确认只加 confirm_count；
- 双时态：valid_to 只写抽取给的世界时间；
- 印象 ≤150 字、超长拒绝不截断；重要度 0~100。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from aris.infra import paths
from aris.memory.backends.base import EntityRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.facts import writer
from aris.memory.library import registry, upgrade
from aris.memory.migrations import MigrationContext
from aris.memory.tools import (
    IMPRESSION_MAX_CHARS,
    resolve_person,
    set_importance,
    update_impression,
)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
CID = "c1"


@pytest.fixture
def backend(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    conn = LiteBackend(tmp_path / "mem.sqlite")
    upgrade.run(conn._conn, MigrationContext(backend="lite", embedding_dim=0))
    conn._conn.commit()
    registry.close_all()
    try:
        yield conn
    finally:
        registry.close_all()
        conn.close()


@pytest.fixture
def person(backend):
    entity_id = backend.upsert_entity(
        EntityRow(
            entity_id="",
            cid=CID,
            type="person",
            name="老张",
            first_seen=NOW,
            last_seen=NOW,
        )
    )
    backend._conn.commit()
    return entity_id


def _write(backend, subject, predicate, value, *, evidence="原话", source="stated", when=NOW):
    return writer.write_fact(
        backend,
        CID,
        subject_id=subject,
        predicate=predicate,
        object_literal=value,
        confidence=0.9,
        source_kind=source,
        evidence=evidence,
        valid_from=when,
    )


def test_single_value_supersedes_without_faking_valid_to(backend, person) -> None:
    first, _ = _write(backend, person, "lives_in", "上海")
    second, confirmed = _write(backend, person, "lives_in", "北京")
    backend._conn.commit()
    assert confirmed is False and second != first
    active = backend.active_facts(CID, subject_id=person)
    assert [f.object_literal for f in active] == ["北京"]
    old = backend.get_fact(CID, first)
    assert old.status == "superseded"
    assert old.superseded_at is not None
    assert old.valid_to is None  # 不拿系统时间冒充世界时间


def test_same_object_confirms_instead_of_new_row(backend, person) -> None:
    first, _ = _write(backend, person, "likes", "联机")
    again, confirmed = _write(backend, person, "likes", "联机")
    backend._conn.commit()
    assert confirmed is True and again == first
    fact = backend.get_fact(CID, first)
    assert fact.confirm_count == 1
    assert len(backend.active_facts(CID, subject_id=person, predicates=("likes",))) == 1


def test_multi_value_coexists(backend, person) -> None:
    _write(backend, person, "likes", "联机")
    _write(backend, person, "likes", "咖啡")
    backend._conn.commit()
    active = backend.active_facts(CID, subject_id=person, predicates=("likes",))
    assert {f.object_literal for f in active} == {"联机", "咖啡"}


def test_evidence_required_and_unknown_predicate_rejected(backend, person) -> None:
    with pytest.raises(ValueError):
        writer.write_fact(
            backend,
            CID,
            subject_id=person,
            predicate="likes",
            object_literal="x",
            confidence=0.5,
            source_kind="stated",
            evidence="",
            valid_from=NOW,
        )
    with pytest.raises(ValueError):
        _write(backend, person, "loves", "x")


def test_update_fact_keeps_history(backend, person) -> None:
    old_id, _ = _write(backend, person, "lives_in", "上海")
    backend._conn.commit()
    new_id = writer.update_fact(backend, CID, old_id, updated_by="model", object_literal="北京")
    backend._conn.commit()
    assert new_id != old_id
    assert backend.get_fact(CID, old_id).status == "superseded"
    new = backend.get_fact(CID, new_id)
    assert new.status == "active" and new.object_literal == "北京"
    assert new.updated_by == "model"


# ---------------------------------------------------------------- 人物卡编辑


def test_resolve_person_ambiguity(backend) -> None:
    for name in ("小林", "小林"):
        backend.upsert_entity(
            EntityRow(
                entity_id="", cid=CID, type="person", name=name, first_seen=NOW, last_seen=NOW
            )
        )
    backend._conn.commit()
    entity, error = resolve_person(backend, CID, "小林")
    assert entity is None
    assert "多个实体" in error


def test_impression_limit_rewrite_not_truncate(backend, person) -> None:
    exact = "字" * IMPRESSION_MAX_CHARS
    assert update_impression(backend, CID, "老张", exact)["ok"] is True
    too_long = update_impression(backend, CID, "老张", exact + "多")
    assert too_long["ok"] is False
    assert backend.get_entity(CID, person).impression == exact  # 没被截断


def test_set_importance_range_and_source(backend, person) -> None:
    assert set_importance(backend, CID, "老张", 88)["ok"] is True
    entity = backend.get_entity(CID, person)
    assert entity.importance == 88 and entity.importance_source == "user"
    assert set_importance(backend, CID, "老张", 101)["ok"] is False


def test_active_facts_respect_valid_to(backend, person) -> None:
    """valid_to 是现实失效时间:过期的事实不再 active。"""
    writer.write_fact(
        backend,
        CID,
        subject_id=person,
        predicate="promised",
        object_literal="周六联机",
        confidence=0.9,
        source_kind="stated",
        evidence="周六见",
        valid_from=NOW - timedelta(days=1),
        valid_to=NOW - timedelta(hours=1),
    )
    backend._conn.commit()
    assert backend.active_facts(CID, subject_id=person) == []
