"""S10 T18：记忆管理面（memory/admin.py）的读写行为。

只用 lite 库：证明界面读写不依赖 PG（`layout.py` 的打开顺序本来就是先 lite）。
覆盖条目列表 / 单条操作 / 统计、人物卡字段、事实更正与撤回、笔记往返。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from aris.infra import paths
from aris.memory import admin
from aris.memory.backends.base import EntityRow, EntryRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.facts import writer
from aris.memory.library import registry, upgrade
from aris.memory.migrations import MigrationContext

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
CID = "c1"


@pytest.fixture
def library(tmp_path, monkeypatch):
    """建一个带一条事件、一个认识的人的 lite 库。"""
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    library_id = str(uuid.uuid4())
    path = tmp_path / "memory" / "libraries" / f"{library_id}.sqlite"
    path.parent.mkdir(parents=True)
    backend = LiteBackend(path)
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.execute(
        "INSERT INTO memory_library (library_id, name, backend, embedding_dim,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (library_id, "验收库", "lite", 0, NOW.isoformat(), NOW.isoformat()),
    )
    backend.insert_entries(
        [
            EntryRow(
                entry_id="",
                cid=CID,
                preset="mid",
                kind="event",
                content="和老张吃了顿饭",
                occurred_from=NOW,
            ),
            EntryRow(
                entry_id="",
                cid="c2",
                preset="mid",
                kind="event",
                content="另一个角色的事",
                occurred_from=NOW,
            ),
        ]
    )
    entity_id = backend.upsert_entity(
        EntityRow(entity_id="", cid=CID, type="person", name="老张", first_seen=NOW, last_seen=NOW)
    )
    writer.write_fact(
        backend,
        CID,
        subject_id=entity_id,
        predicate="lives_in",
        object_literal="上海",
        confidence=0.9,
        source_kind="stated",
        evidence="他说住在上海",
        valid_from=NOW,
    )
    backend._conn.commit()
    registry.close_all()
    try:
        yield library_id, entity_id
    finally:
        registry.close_all()
        backend.close()


def test_entries_list_patch_and_stats(library) -> None:
    library_id, _entity = library
    rows = admin.list_entries(library_id, CID)
    assert len(rows) == 1
    # 同一个库、不同 cid：各自只看到自己的条目
    assert [row["content"] for row in admin.list_entries(library_id, "c2")] == ["另一个角色的事"]
    entry_id = rows[0]["entry_id"]
    assert rows[0]["w_eff"] > 0

    admin.patch_entry(library_id, CID, entry_id, "set-weight", weight=512)
    assert admin.get_entry(library_id, CID, entry_id)["weight"] == 512

    admin.patch_entry(library_id, CID, entry_id, "mark-important")
    marked = admin.get_entry(library_id, CID, entry_id)
    assert marked["preset"] == "core" and marked["weight"] == 2048

    admin.patch_entry(library_id, CID, entry_id, "pin")
    assert admin.get_entry(library_id, CID, entry_id)["pinned_at"] is not None
    admin.patch_entry(library_id, CID, entry_id, "visibility", visibility="private")
    assert admin.get_entry(library_id, CID, entry_id)["visibility"] == "private"

    stats = admin.statistics(library_id, CID)
    assert stats["total"] == 1
    assert stats["by_kind"] == {"event": 1}
    assert stats["hit_total"] == 0

    with pytest.raises(ValueError):
        admin.patch_entry(library_id, CID, entry_id, "set-weight", weight=0)
    with pytest.raises(LookupError):
        admin.patch_entry(library_id, CID, "missing", "pin")


def test_people_cards_and_fact_edits(library) -> None:
    library_id, entity_id = library
    people = admin.list_people(library_id, CID)
    assert [p["entity_id"] for p in people] == [entity_id]
    card = people[0]
    assert card["name"] == "老张"
    assert any(slot["label"] == "住哪" and slot["value"] == "上海" for slot in card["slots"])

    admin.set_impression(library_id, CID, entity_id, "靠谱的人")
    admin.set_importance(library_id, CID, entity_id, 88)
    admin.set_owner(library_id, CID, entity_id)
    admin.pin_person(library_id, CID, entity_id, True)
    admin.rename_person(library_id, CID, entity_id, "张哥")
    updated = admin.list_people(library_id, CID)[0]
    assert updated["impression"] == "靠谱的人"
    assert updated["importance"] == 88
    assert updated["is_owner"] is True
    assert updated["pinned_at"] is not None
    assert updated["name"] == "张哥"
    assert "老张" in updated["aliases"]

    fact_id = updated["facts"][0]["fact_id"]
    result = admin.update_fact(library_id, CID, fact_id, object_literal="北京", confidence=0.7)
    assert result["new"] != fact_id
    assert admin.list_people(library_id, CID)[0]["facts"][0]["value"] == "北京"

    new_id = result["new"]
    admin.remove_fact(library_id, CID, new_id)
    # 没有生效事实后不再「有卡」（卡是查询现算的），但实体本身还在
    assert admin.list_people(library_id, CID) == []
    remaining = admin.list_people(library_id, CID, with_card_only=False)
    assert remaining[0]["facts"] == []


def test_notes_roundtrip(library) -> None:
    _library_id, _entity = library
    written = admin.note_write(CID, "标题\n正文")
    note_id = written["note_id"]
    assert [n["note_id"] for n in admin.notes_list(CID)] == [note_id]
    assert admin.notes_list(CID, "正文")[0]["note_id"] == note_id
    assert admin.note_read(CID, note_id)["content"] == "标题\n正文"
    admin.note_write(CID, "标题\n改过", note_id)
    assert admin.note_read(CID, note_id)["content"] == "标题\n改过"
    # 笔记按 cid 分文件：另一个角色看不到这条
    other = admin.note_write("c2", "别人的笔记")["note_id"]
    assert [n["note_id"] for n in admin.notes_list(CID)] == [note_id]
    assert [n["note_id"] for n in admin.notes_list("c2")] == [other]
    admin.note_delete(CID, note_id)
    assert admin.notes_list(CID) == []
    assert admin.note_read(CID, note_id) is None
