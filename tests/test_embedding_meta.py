"""S5b：embedding 元信息与「库绑定模型身份」（S5 §8 / `MEMORY.md` §12.1）。

核心不变量：**同维度不同模型也不可互换**。只比维度会让「换了模型但维度恰好一样」
静默通过——向量照样能存能查，只是没有意义。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aris.inference import embedding_meta as meta

# ---------------------------------------------------------------------------
# EmbeddingMeta
# ---------------------------------------------------------------------------


def test_meta_validates_dimension_and_pooling() -> None:
    with pytest.raises(meta.EmbeddingMetaError):
        meta.EmbeddingMeta(dimension=0)
    with pytest.raises(meta.EmbeddingMetaError):
        meta.EmbeddingMeta(dimension=384, pooling="max")
    with pytest.raises(meta.EmbeddingMetaError):
        meta.EmbeddingMeta(dimension=384, max_length=0)


def test_meta_roundtrip(tmp_path: Path) -> None:
    original = meta.EmbeddingMeta(
        dimension=384,
        pooling=meta.POOLING_MEAN,
        normalize=False,
        query_prefix="query: ",
        document_prefix="passage: ",
        max_length=8192,
    )
    path = meta.write_meta(tmp_path, original)
    assert path == tmp_path / "embedding.json"
    restored = meta.read_meta(tmp_path)
    assert restored == original


def test_meta_omits_empty_prefixes_on_disk(tmp_path: Path) -> None:
    """没有前缀的模型（Granite）不该在文件里留空键，免得被误读成「要空前缀」。"""
    meta.write_meta(tmp_path, meta.EmbeddingMeta(dimension=384))
    data = json.loads((tmp_path / "embedding.json").read_text(encoding="utf-8"))
    assert "query_prefix" not in data
    assert "document_prefix" not in data
    assert data["pooling"] == meta.POOLING_CLS


def test_read_meta_missing_returns_none(tmp_path: Path) -> None:
    assert meta.read_meta(tmp_path) is None


def test_read_meta_corrupt_raises(tmp_path: Path) -> None:
    (tmp_path / "embedding.json").write_text("not json", encoding="utf-8")
    with pytest.raises(meta.EmbeddingMetaError):
        meta.read_meta(tmp_path)


def test_probed_dimension_wins() -> None:
    """加载后探测到的维度优先：模型说了算，声明值只是兜底（S5 §4「加载后探测校正」）。"""
    declared = meta.EmbeddingMeta(dimension=768)
    assert declared.effective_dimension == 768
    probed = meta.EmbeddingMeta(dimension=768, probed_dimension=384)
    assert probed.effective_dimension == 384


# ---------------------------------------------------------------------------
# ModelIdentity：同维度不同模型不可互换
# ---------------------------------------------------------------------------


def test_identity_requires_all_three_parts() -> None:
    a = meta.ModelIdentity(provider="local", model="granite-97m", revision="abc", dimension=384)
    assert a.matches(a)
    # 同维度、同 provider，只有 model 不同 → 不匹配
    b = meta.ModelIdentity(provider="local", model="bekko-a25m", revision="abc", dimension=384)
    assert not a.matches(b)
    # 同模型、不同 revision → 不匹配（训练数据/量化可能变了）
    c = meta.ModelIdentity(provider="local", model="granite-97m", revision="def", dimension=384)
    assert not a.matches(c)
    # provider 不同 → 不匹配
    d = meta.ModelIdentity(provider="remote", model="granite-97m", revision="abc", dimension=384)
    assert not a.matches(d)


def test_identity_label_readable() -> None:
    identity = meta.ModelIdentity(provider="local", model="granite-97m", revision="abc")
    assert identity.label == "local/granite-97m@abc"
    assert meta.ModelIdentity(provider="local", model="x").label == "local/x"


def test_identity_json_safe() -> None:
    identity = meta.ModelIdentity(provider="local", model="granite-97m", dimension=384)
    json.dumps(identity.to_dict(), ensure_ascii=False)


# ---------------------------------------------------------------------------
# 推荐清单必须带完整元信息
# ---------------------------------------------------------------------------


def test_recommended_embedding_items_carry_metadata() -> None:
    """推荐模型的元信息必须写全：pooling / 前缀推不出来，不能留到用户手填。"""
    from aris.inference.catalog import recommended

    for item in recommended.recommended_for("embedding"):
        assert item.meta is not None, f"{item.model_id} 缺 embedding 元信息"
        assert item.dimension > 0
        assert item.meta.pooling in meta.POOLING_CHOICES
        assert item.meta.max_length > 0


def test_granite_uses_cls_pooling_not_mean() -> None:
    """Granite 是 ModernBERT + CLS pooling；按 mean 处理会让向量质量明显下降。"""
    from aris.inference.catalog import recommended

    granite = recommended.default_embedding()
    assert granite.meta is not None
    assert granite.meta.pooling == meta.POOLING_CLS
    assert granite.meta.query_prefix == ""  # 无前缀


def test_non_embedding_recommended_has_no_meta() -> None:
    """chat / decision 推荐项（v1 为空）即使将来出现，也不该有 embedding 元信息。"""
    from aris.inference.catalog import recommended

    for item in recommended.RECOMMENDED:
        if item.kind != "embedding":
            assert item.meta is None
