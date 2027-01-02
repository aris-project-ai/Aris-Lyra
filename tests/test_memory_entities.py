"""S10 T12：实体消歧、合并与平台身份（facts/entities.py、identities.py）。

守的契约（`MEMORY.md` §5.3 / §14 / §16）：

- 归一化 → blocking → 判定 → 合并；只在同一 cid、同一 type 内；
- 有决策模型用布尔判定，没有用「地板 + 偏移」，不把 0.85 当普适常数；
- 合并后 identities / facts / event links 改绑，is_owner 保留，印象不机械拼接；
- 解析不到发言人就新建实体，绝不按 last_seen 兜底。
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from aris.infra import paths
from aris.memory.backends.base import EntityRow, EntryRow, FactRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.facts import entities, identities
from aris.memory.library import registry, upgrade
from aris.memory.migrations import MigrationContext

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


def _entity(backend, name: str, *, type: str = "person", aliases=(), impression=None, owner=False):
    return backend.upsert_entity(
        EntityRow(
            entity_id="",
            cid=CID,
            type=type,
            name=name,
            aliases=list(aliases),
            impression=impression,
            is_owner=owner,
            first_seen=NOW,
            last_seen=NOW,
        )
    )


# ---------------------------------------------------------------- 归一化与判定


def test_normalize_strips_punctuation_and_case() -> None:
    assert entities.normalize("  「Alice」。 ") == entities.normalize("alice")
    assert entities.normalize("老张！") == "老张"


def test_same_entity_uses_floor_offset_without_decision(monkeypatch) -> None:
    """无决策模型：阈值 = 地板 + 偏移，不是固定的 0.85。"""
    monkeypatch.setattr(entities, "_decision_same", lambda a, b: None)
    monkeypatch.setattr(entities, "_similarity_floor", lambda: 0.73)
    assert entities.same_entity("张哥", "老张", similarity=0.9) is True
    monkeypatch.setattr(entities, "_similarity_floor", lambda: 0.0)
    assert entities.same_entity("张哥", "老张", similarity=0.9) is True
    assert entities.same_entity("张哥", "老张", similarity=0.6) is False
    assert entities.same_entity("老张", "老张") is True


def test_same_entity_prefers_decision_model(monkeypatch) -> None:
    monkeypatch.setattr(entities, "_decision_same", lambda a, b: True)
    assert entities.same_entity("完全不同的字", "另一串字", similarity=0.1) is True
    monkeypatch.setattr(entities, "_decision_same", lambda a, b: False)
    assert entities.same_entity("老张", "老张", similarity=1.0) is False


def test_candidates_never_cross_type(backend) -> None:
    """同名的人和地点不能成为彼此的合并候选。"""
    person = _entity(backend, "Alex")
    _entity(backend, "Alex", type="place")
    backend._conn.commit()
    candidates = entities.find_candidates(backend, CID, "Alex", entity_type="person")
    assert [c.entity.entity_id for c in candidates] == [person]


def test_candidates_include_vector_blocking(backend, monkeypatch) -> None:
    """full 路径:名字不精确但向量够近时进候选(地板 + 宽松偏移)。"""
    target = _entity(backend, "老张")
    _entity(backend, "完全无关的名字")
    backend._conn.commit()

    def _fake_embed(texts):
        return [[1.0, 0.0] if "张" in text else [0.0, 1.0] for text in texts]

    monkeypatch.setattr(entities, "_embed", _fake_embed)
    monkeypatch.setattr(entities, "_similarity_floor", lambda: 0.5)
    candidates = entities.find_candidates(backend, CID, "张哥", entity_type="person")
    assert target in [c.entity.entity_id for c in candidates]
    assert any(c.similarity is not None for c in candidates)


def test_candidates_match_aliases(backend) -> None:
    entity_id = _entity(backend, "老张", aliases=["张哥"])
    backend._conn.commit()
    candidates = entities.find_candidates(backend, CID, "张哥", entity_type="person")
    assert entity_id in [c.entity.entity_id for c in candidates]


# ---------------------------------------------------------------- 合并


def test_merge_rebinds_refs_and_keeps_owner(backend) -> None:
    canonical = _entity(backend, "老张", impression="说话冲")
    other = _entity(backend, "张哥", owner=True)
    identity_entity = other
    backend.link_identity(
        CID,
        identity_entity,
        platform="matrix",
        user_id="@zhang:example",
        nickname="张哥",
        seen_at=NOW,
    )
    fact_id = backend.insert_fact(
        FactRow(
            fact_id="",
            cid=CID,
            subject_id=other,
            predicate="likes",
            object_literal="联机",
            confidence=0.9,
            source_kind="stated",
            weight=1024,
            valid_from=NOW,
        )
    )
    entry_id = backend.insert_entries(
        [
            EntryRow(
                entry_id="",
                cid=CID,
                preset="mid",
                kind="event",
                content="一起打游戏",
                occurred_from=NOW,
                schema_version="v1",
            )
        ]
    )[0]
    backend.link_event_entities(entry_id, [(other, "subject")])
    backend._conn.commit()

    stats = entities.merge_entities(backend, CID, canonical, [other], now=NOW)
    backend._conn.commit()

    assert stats.merged == 1
    assert stats.identities == 1 and stats.facts == 1 and stats.links == 1
    merged = backend.get_entity(CID, canonical)
    assert merged is not None
    assert merged.is_owner is True
    assert "张哥" in merged.aliases
    assert merged.impression == "说话冲"  # 印象不机械拼接
    assert backend.get_entity(CID, other) is None
    assert backend.resolve_identity(CID, platform="matrix", user_id="@zhang:example") == canonical
    assert backend.get_fact(CID, fact_id).subject_id == canonical


def test_merge_takes_impression_when_canonical_empty(backend) -> None:
    canonical = _entity(backend, "A")
    other = _entity(backend, "B", impression="另一段印象")
    backend._conn.commit()
    entities.merge_entities(backend, CID, canonical, [other])
    assert backend.get_entity(CID, canonical).impression == "另一段印象"


def test_merge_keeps_both_impressions_with_source(backend) -> None:
    """两段印象都留、各标来源;不拼接、也不强制重写。"""
    canonical = _entity(backend, "A", impression="第一段")
    other = _entity(backend, "B", impression="第二段")
    backend.link_identity(
        CID, other, platform="matrix", user_id="@b:example", nickname="小B", seen_at=NOW
    )
    backend._conn.commit()
    stats = entities.merge_entities(backend, CID, canonical, [other])
    assert stats.merged == 1
    impression = backend.get_entity(CID, canonical).impression
    assert "A\n第一段" in impression
    assert "matrix-小B B\n第二段" in impression
    assert impression.index("第一段") < impression.index("第二段")


# ---------------------------------------------------------------- 平台身份


def test_resolve_speaker_creates_then_reuses(backend) -> None:
    first = identities.resolve_speaker(
        backend, CID, platform="matrix", user_id="@u1:example", nickname="小明", seen_at=NOW
    )
    second = identities.resolve_speaker(
        backend, CID, platform="matrix", user_id="@u1:example", nickname="小明", seen_at=NOW
    )
    assert first == second
    entity = backend.get_entity(CID, first)
    assert entity is not None and entity.name == "小明" and entity.importance == 50


def test_resolve_speaker_never_falls_back_to_last_seen(backend) -> None:
    """陌生人必须新建实体，绝不能挂到最近出现过的人身上。"""
    known = identities.resolve_speaker(
        backend, CID, platform="matrix", user_id="@u1:example", nickname="小明", seen_at=NOW
    )
    stranger = identities.resolve_speaker(
        backend, CID, platform="matrix", user_id="@u2:example", seen_at=NOW
    )
    assert stranger != known
    assert backend.get_entity(CID, stranger).name == "用户_xample"


def test_nickname_change_keeps_identity(backend) -> None:
    entity_id = identities.resolve_speaker(
        backend, CID, platform="matrix", user_id="@u1:example", nickname="小明", seen_at=NOW
    )
    same = identities.resolve_speaker(
        backend, CID, platform="matrix", user_id="@u1:example", nickname="阿明", seen_at=NOW
    )
    assert same == entity_id  # 改名不裂卡


def test_identity_tips_only_on_nickname_change(backend) -> None:
    """昵称变更提示只发一次;首次登记不提示(§14)。"""
    from aris.memory.facts.identities import identity_tips, reset_tip_state

    reset_tip_state()
    identities.resolve_speaker(
        backend, CID, platform="matrix", user_id="@u1", nickname="小明", seen_at=NOW
    )
    assert identity_tips(backend, CID) == []
    identities.resolve_speaker(
        backend, CID, platform="matrix", user_id="@u1", nickname="阿明", seen_at=NOW
    )
    tips = identity_tips(backend, CID)
    assert len(tips) == 1
    assert tips[0].startswith("System Tip:")
    assert "小明" in tips[0] and "阿明" in tips[0]
    assert identity_tips(backend, CID) == []


def test_decision_timeout_comes_from_config(tmp_path, monkeypatch) -> None:
    """本地决策模型冷启动很慢：超时读 decision.toml，不再硬编码 2 秒。"""
    from aris.core.connection import decision as decision_mod
    from aris.core.connection.decision.conf import reset_decision_config
    from aris.memory.facts import entities

    cfg = tmp_path / "decision.toml"
    cfg.write_text('mode = "dedicated"\nmodel = "p/m"\ntimeout_seconds = 42\n', encoding="utf-8")
    monkeypatch.setattr(
        "aris.infra.toml.config_path", lambda name: cfg if name == "decision.toml" else None
    )
    reset_decision_config()
    captured: dict = {}

    def fake_decide(providers, ref, *, state, questions, timeout_s):
        captured["timeout_s"] = timeout_s
        return {"same": decision_mod.DecisionAnswer(qid="same", qtype="noul", value=0.9)}

    monkeypatch.setattr(decision_mod, "decide", fake_decide)
    # decide 已 fake，providers 内容无关；隔离掉 get_settings 缓存里的 providers.toml 路径
    monkeypatch.setattr("aris.core.connection.llm.config.load_providers", lambda path: object())
    try:
        assert entities._decision_same("a", "b") is True
        assert captured["timeout_s"] == 42.0
    finally:
        reset_decision_config()
