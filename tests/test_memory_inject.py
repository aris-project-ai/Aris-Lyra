"""S10 T8：常驻四块注入（recall/inject.py）+ 开库层（library/registry.py）。

守的是契约的四条：四块取法与配额、可见性只取 normal、注入只进请求副本、
取数失败降级不阻断对话。人物块走读取侧（选卡 + 槽位投影渲染），写入侧在 T12。
lite 零成本全覆盖；full 用真 PG（未运行自动跳过，与 T5/T7 同口径）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from aris.memory.backends.base import EntityRow, EntryRow, FactRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.conf import MemoryConfig
from aris.memory.library import layout, registry, upgrade
from aris.memory.migrations import MigrationContext
from aris.memory.recall.inject import build_inject_text
from aris.service.memory import inject_context as bus_memory_inject_context

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CID = "c1"


def _entry(**kw) -> EntryRow:
    base = {
        "entry_id": str(uuid.uuid4()),
        "cid": CID,
        "preset": "core",
        "kind": "event",
        "content": "正文内容",
        "brief": "一句话摘要",
        "occurred_from": NOW - timedelta(days=1),
        "occurred_from_tz": "Asia/Shanghai",
        "occurred_from_off": 28800,
        "schema_version": "v1",
        "weight": 2048,
        "last_reinforced_at": NOW - timedelta(days=1),
    }
    base.update(kw)
    return EntryRow(**base)


def _entity(**kw) -> EntityRow:
    base = {
        "entity_id": str(uuid.uuid4()),
        "cid": CID,
        "type": "person",
        "name": "小林",
    }
    base.update(kw)
    return EntityRow(**base)


def _fact(entity_id: str, predicate: str, value: str, **kw) -> FactRow:
    base = {
        "fact_id": str(uuid.uuid4()),
        "cid": CID,
        "subject_id": entity_id,
        "predicate": predicate,
        "confidence": 0.9,
        "source_kind": "stated",
        "weight": 1024,
        "valid_from": NOW - timedelta(days=2),
        "object_literal": value,
        "last_reinforced_at": NOW - timedelta(days=1),
    }
    base.update(kw)
    return FactRow(**base)


@pytest.fixture
def lite_db(tmp_path):
    backend = LiteBackend(tmp_path / "mem.sqlite")
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.commit()
    yield backend
    backend.close()


def _cfg(**inject_kw) -> MemoryConfig:
    cfg = MemoryConfig()
    for key, value in inject_kw.items():
        setattr(cfg.inject, key, value)
    return cfg


# ------------------------------------------------------------------ 关键块


def test_key_block_pinned_first_and_quota(lite_db) -> None:
    """钉住排块首、段内按 pinned_at 降；仍占配额（默认 7，本例只放 3 条验证顺序）。"""
    pinned_old = _entry(brief="钉住旧", pinned_at=NOW - timedelta(days=5))
    pinned_new = _entry(brief="钉住新", pinned_at=NOW - timedelta(days=1))
    normal = _entry(brief="普通关键条")
    lite_db.insert_entries([normal, pinned_old, pinned_new])
    lite_db._conn.commit()
    text = build_inject_text(lite_db, CID, _cfg(), now=NOW)
    assert text.index("钉住新") < text.index("钉住旧") < text.index("普通关键条")
    # 前缀按条目自身的时区换算墙上时间：12:00 UTC + Asia/Shanghai(UTC+8) = 20:00
    assert "[2026-12-08 20:00]" in text
    assert "[记忆·近期]" not in text or "钉住" not in text.split("[记忆·近期]")[1]


def test_naive_now_does_not_break_injection(lite_db) -> None:
    """chat 传的是 naive `datetime.now()`：注入层必须自行转 aware，不能静默失败（回归）。"""
    lite_db.insert_entries([_entry(brief="摘要")])
    lite_db._conn.commit()
    text = build_inject_text(lite_db, CID, _cfg(), now=datetime.now())
    assert "摘要" in text


def test_key_block_quota_and_below_threshold_excluded(lite_db) -> None:
    """w_eff < 512 不进关键块；配额 key_max 生效。"""
    key = [_entry(brief=f"关键{i}") for i in range(3)]
    low = _entry(
        brief="低分事件", preset="mid", weight=128, last_reinforced_at=NOW - timedelta(days=1)
    )
    lite_db.insert_entries([*key, low])
    lite_db._conn.commit()
    text = build_inject_text(lite_db, CID, _cfg(key_max=2), now=NOW)
    key_part = text.split("[记忆·近期]")[0]
    assert key_part.count("关键0") + key_part.count("关键1") + key_part.count("关键2") == 2
    assert "低分事件" not in text.split("[记忆·近期]")[0]


def test_private_sealed_hidden_not_injected(lite_db) -> None:
    """四块只取 visibility=normal（private/sealed/hidden 全排除）。"""
    entries = [
        _entry(brief="正常条"),
        _entry(brief="私有条", visibility="private"),
        _entry(brief="密封条", visibility="sealed"),
        _entry(brief="隐藏条", visibility="hidden"),
    ]
    lite_db.insert_entries(entries)
    lite_db._conn.commit()
    text = build_inject_text(lite_db, CID, _cfg(), now=NOW)
    assert "正常条" in text
    assert "私有条" not in text and "密封条" not in text and "隐藏条" not in text


def test_recent_excludes_key_and_fallback(lite_db) -> None:
    """近期块排除已进关键的同条目；窗口内无事件时空窗回退最近可检索条。"""
    in_window_key = _entry(brief="既关键又近期", occurred_from=NOW - timedelta(days=1))
    in_window_mid = _entry(
        brief="近期普通",
        preset="mid",
        weight=128,
        occurred_from=NOW - timedelta(days=2),
        last_reinforced_at=NOW - timedelta(days=2),
    )
    lite_db.insert_entries([in_window_key, in_window_mid])
    lite_db._conn.commit()
    text = build_inject_text(lite_db, CID, _cfg(), now=NOW)
    recent = text.split("[记忆·近期]")[1]
    assert "近期普通" in recent
    assert "既关键又近期" not in recent
    # 空窗：只剩窗口外条目时回退
    lite_db2_text = build_inject_text(lite_db, CID, _cfg(event_days=0), now=NOW)
    assert "[记忆·近期]" in lite_db2_text


def test_brief_fallback_and_truncation(lite_db) -> None:
    """brief 为空回退 content；超 80 字硬截断加省略号且不超上限。"""
    long_content = "长" * 100
    entry = _entry(content=long_content, brief="")
    lite_db.insert_entries([entry])
    lite_db._conn.commit()
    text = build_inject_text(lite_db, CID, _cfg(), now=NOW)
    key_part = text.split("[记忆·关键]")[1].split("\n")[1]
    body = key_part.split("] ", 1)[1]
    assert len(body) == 80 and body.endswith("…")


# ------------------------------------------------------------------ 两周记块


def test_fortnightly_block_and_switches(lite_db) -> None:
    """最新一篇进块；总开关或子开关关 → 整块不出现。"""
    journal = _entry(kind="fortnightly_journal", brief=None, content="两周记正文", preset="mid")
    lite_db.insert_entries([journal])
    lite_db._conn.commit()
    text = build_inject_text(lite_db, CID, _cfg(), now=NOW)
    assert "[记忆·两周记]" in text and "两周记正文" in text
    cfg = _cfg()
    cfg.fortnightly.enabled = False
    assert "[记忆·两周记]" not in build_inject_text(lite_db, CID, cfg, now=NOW)
    cfg2 = _cfg(fortnightly=False)
    assert "[记忆·两周记]" not in build_inject_text(lite_db, CID, cfg2, now=NOW)


# ------------------------------------------------------------------ 人物块


def test_people_block_slots_owner_and_inferred(lite_db) -> None:
    """槽位投影 + 主人标记 + inferred「你好像提过」措辞；<2 槽位整张跳过。"""
    owner = _entity(name="老张", is_owner=True, impression="说话冲但没恶意")
    thin = _entity(name="路人甲")
    lite_db.upsert_entity(owner)
    lite_db.upsert_entity(thin)
    lite_db.insert_fact(_fact(owner.entity_id, "works_at", "游戏公司做后端"))
    lite_db.insert_fact(_fact(owner.entity_id, "promised", "周六联机", source_kind="inferred"))
    lite_db.insert_fact(_fact(thin.entity_id, "works_at", "卖菜"))
    lite_db._conn.commit()
    text = build_inject_text(lite_db, CID, _cfg(), now=NOW)
    assert "[记忆·人物]" in text
    assert "老张" in text and "主人" in text
    assert "在做：游戏公司做后端" in text
    assert "你好像提过：周六联机" in text
    assert "路人甲" not in text  # 只有 1 个槽位 → 整张跳过


def test_people_block_switch_and_empty(lite_db) -> None:
    """people_card 关 → 不注入人物块（事实照样在库里）。"""
    person = _entity(name="小林")
    lite_db.upsert_entity(person)
    lite_db.insert_fact(_fact(person.entity_id, "works_at", "设计师"))
    lite_db.insert_fact(_fact(person.entity_id, "lives_in", "上海"))
    lite_db._conn.commit()
    assert "[记忆·人物]" in build_inject_text(lite_db, CID, _cfg(), now=NOW)
    assert "[记忆·人物]" not in build_inject_text(lite_db, CID, _cfg(people_card=False), now=NOW)


# ------------------------------------------------------------------ 空与降级


def test_empty_library_returns_empty_text(lite_db) -> None:
    assert build_inject_text(lite_db, CID, _cfg(), now=NOW) == ""


def test_service_inject_context_degrades_without_library() -> None:
    """服务层：未绑定（无 library_id）→ 空串不抛错。"""
    from aris.memory.service import MemoryService

    assert MemoryService().inject_context(CID) == ""


# ------------------------------------------------------------------ registry


def test_registry_opens_lite_and_caches(tmp_path, monkeypatch) -> None:
    """按 library_id 开 lite 库；命中缓存复用同一实例。"""
    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))
    library_id = str(uuid.uuid4())
    path = layout.sqlite_path(library_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = LiteBackend(path)._conn
    upgrade.run(conn, MigrationContext(backend="lite", embedding_dim=0))
    conn.execute(
        "INSERT INTO memory_library (library_id, name, backend, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (library_id, "测试库", "lite", "2026-12-09T00:00:00", "2026-12-09T00:00:00"),
    )
    conn.commit()
    conn.close()
    registry.close_all()
    try:
        with registry.open_library(library_id, conn=None) as first:
            assert first is not None and first.backend == "lite"
            with registry.open_library(library_id, conn=None) as second:
                assert second is first
    finally:
        registry.close_all()


def test_registry_missing_library_yields_none(tmp_path, monkeypatch) -> None:
    """不存在的 library_id → None（调用方降级，不建表不抛错）。"""
    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))
    registry.close_all()
    with registry.open_library(str(uuid.uuid4()), conn=None) as backend:
        assert backend is None


# ------------------------------------------------------------------ chat 接线


def _stub_engine():
    return SimpleNamespace(
        providers=SimpleNamespace(
            all_model_ids=lambda: ["m1"],
            chat_models=lambda: ["m1"],
            all_model_refs=lambda: ["m1"],
            default_model="m1",
            resolve_default_model=lambda: "m1",
        )
    )


def test_chat_system_prompt_contains_inject_hint(tmp_path) -> None:
    """§6.1 解释句在构造时进 system prompt（保持静态）。"""
    from aris.chat.session import ChatSession

    session = ChatSession(
        _stub_engine(),
        model_id="m1",
        cid=CID,
        system_prompt="人设",
        tools_enabled=False,
        data_dir=tmp_path,
    )
    assert "不是对方说的话" in session.history[0].content


def test_chat_build_request_only_mutates_copy(tmp_path, monkeypatch) -> None:
    """注入只进请求副本：history 原文不变，副本末条 user 开头带标记块。"""
    from aris.chat.session import ChatSession

    captured: dict[str, object] = {}

    def fake_inject(cid, *, now=None, **kw):
        captured["cid"] = cid
        return "[记忆·关键]\n- [2026-12-09 12:00] 测试摘要"

    with bus_memory_inject_context.override(fake_inject):
        session = ChatSession(
            _stub_engine(),
            model_id="m1",
            cid=CID,
            system_prompt="人设",
            tools_enabled=False,
            data_dir=tmp_path,
        )
        from aris.core.connection.llm import Message, MessageRole

        session.history.append(Message(role=MessageRole.USER, content="你好"))
        session._history_stamps.append(NOW.replace(tzinfo=None))
        before = list(session.history)
        request = session._build_request()
    assert captured["cid"] == CID
    assert session.history == before  # history 不变（DoD 第 4 条）
    last_user = [m for m in request if m.role == MessageRole.USER][-1]
    assert last_user.content.startswith("[记忆·关键]")
    assert "你好" in last_user.content


def test_service_inject_resolves_cid_to_library(lite_db, monkeypatch) -> None:
    """服务层：没传 library_id 时按 cid 的绑定取库（T16 已有 library_for）。"""
    from contextlib import contextmanager

    from aris.memory.service import MemoryService

    lite_db.insert_entries([_entry(brief="绑定库里的关键条")])
    lite_db._conn.commit()

    @contextmanager
    def fake_open(library_id, *, conn):
        assert library_id == "lib-1"
        yield lite_db

    @contextmanager
    def fake_connect():
        yield object()

    from aris.memory import service as service_mod

    monkeypatch.setattr("aris.memory.library.registry.library_id_for", lambda cid: "lib-1")
    monkeypatch.setattr("aris.memory.library.registry.open_library", fake_open)
    monkeypatch.setattr(service_mod, "bus_store_connect", fake_connect)

    text = MemoryService().inject_context(CID)
    assert "绑定库里的关键条" in text
