"""S10 T13：角色笔记（memory/notes.py + 常驻工具）。

守的契约（`MEMORY.md` §7.4）：

- 每角色独立 SQLite，不进记忆库、不依赖记忆库是否初始化；
- 一条 = 一段纯文本，第一行即标题；
- LIKE 子串检索，空 query = 最近更新；
- 超条数 / 超字数**拒绝并提示**，不静默截断；
- cid 进路径，必须防目录穿越。
"""

from __future__ import annotations

import pytest

from aris.infra import paths
from aris.memory import notes
from aris.memory.conf import MemoryConfig


@pytest.fixture(autouse=True)
def data_env(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    return tmp_path


def _config(monkeypatch, *, max_count: int = 500, max_chars: int = 4000) -> None:
    config = MemoryConfig()
    config.notes.max_count = max_count
    config.notes.max_chars = max_chars
    monkeypatch.setattr("aris.memory.notes.get_memory_config", lambda: config)


def test_crud_roundtrip() -> None:
    written = notes.note_write("c1", "周末计划\n周六打游戏，周日看书。")
    assert written["ok"] is True
    note_id = written["note_id"]

    read = notes.note_read("c1", note_id)
    assert read["ok"] is True
    assert read["note"]["content"].startswith("周末计划")
    assert "created_at" not in read["note"]  # 默认不返回时间

    with_time = notes.note_read("c1", note_id, include_time=True)
    assert with_time["note"]["created_at"] and with_time["note"]["updated_at"]

    updated = notes.note_write("c1", "周末计划\n改成在家休息。", note_id)
    assert updated["ok"] is True and updated["note_id"] == note_id
    assert "在家休息" in notes.note_read("c1", note_id)["note"]["content"]

    founded = notes.note_search("c1", "在家")
    assert [note["note_id"] for note in founded["notes"]] == [note_id]

    assert notes.note_delete("c1", note_id)["ok"] is True
    assert notes.note_read("c1", note_id)["ok"] is False


def test_empty_content_rejected() -> None:
    assert notes.note_write("c1", "   \n ")["ok"] is False


def test_search_escapes_like_wildcards() -> None:
    """查询里的 % / _ 按字面匹配，不当通配符。"""
    percent = notes.note_write("c1", "进度 100% 完成")["note_id"]
    other = notes.note_write("c1", "进度 1005 完成")["note_id"]
    hits = notes.note_search("c1", "100%")["notes"]
    assert [note["note_id"] for note in hits] == [percent]
    assert other not in [note["note_id"] for note in hits]
    underscore = notes.note_write("c1", "a_b")["note_id"]
    assert [n["note_id"] for n in notes.note_search("c1", "a_")["notes"]] == [underscore]


def test_empty_query_lists_recent_first() -> None:
    first = notes.note_write("c1", "第一条")["note_id"]
    second = notes.note_write("c1", "第二条")["note_id"]
    listed = notes.note_search("c1")["notes"]
    assert [note["note_id"] for note in listed] == [second, first]


def test_character_isolation() -> None:
    a = notes.note_write("c1", "属于 c1")["note_id"]
    b = notes.note_write("c2", "属于 c2")["note_id"]
    assert notes.note_read("c2", a)["ok"] is False
    assert notes.note_read("c1", b)["ok"] is False
    assert notes.notes_path("c1") != notes.notes_path("c2")
    assert notes.notes_path("c1").parent.name == "c1"


def test_cid_traversal_rejected() -> None:
    for bad in ("../x", "a/b", "..", ".", "", "x\\y"):
        with pytest.raises(ValueError):
            notes.notes_path(bad)


def test_char_limit_rejects_not_truncates(monkeypatch) -> None:
    _config(monkeypatch, max_chars=10)
    assert notes.note_write("c1", "字" * 11)["ok"] is False
    written = notes.note_write("c1", "字" * 10)
    assert written["ok"] is True
    assert len(notes.note_read("c1", written["note_id"])["note"]["content"]) == 10


def test_count_limit_only_blocks_new(monkeypatch) -> None:
    _config(monkeypatch, max_count=1)
    first = notes.note_write("c1", "唯一一条")["note_id"]
    assert notes.note_write("c1", "第二条")["ok"] is False
    assert notes.note_write("c1", "更新第一条", first)["ok"] is True


def test_notes_work_without_memory_library() -> None:
    """笔记只依赖角色目录：没有记忆库、没有 PG 也能用。"""
    assert notes.note_write("c1", "独立存储")["ok"] is True
    assert notes.notes_path("c1").is_file()


def test_tools_use_context_cid() -> None:
    from aris.core.tools import ToolContext
    from aris.memory.tools import memory_note_read, memory_note_search, memory_note_write

    context = ToolContext(cid="c1")
    note_id = memory_note_write("工具写入", _context=context)["note_id"]
    assert memory_note_read(note_id, _context=context)["ok"] is True
    assert memory_note_search(None, _context=context)["notes"]
    # 没有 cid 时明确报错，不猜角色
    assert memory_note_read(note_id, _context=ToolContext())["ok"] is False
