"""S5b T3：模型目录（四层结构 / manifest / 推荐清单 / 下载计划）。

下载本身要联网，这里只测**不联网的部分**：路径、manifest 往返、格式 → 后端、
URL 拼装、磁盘检查、离线拒绝。真下载在 T6 的 integration 用例里跑。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aris.inference import download
from aris.inference.catalog import models, recommended

# ---------------------------------------------------------------------------
# 路径与 manifest
# ---------------------------------------------------------------------------


def test_model_id_validation() -> None:
    assert models.valid_model_id("granite-embedding-97m-multilingual-r2")
    assert models.valid_model_id("a")
    assert not models.valid_model_id("Upper")
    assert not models.valid_model_id("../escape")
    assert not models.valid_model_id("")
    assert not models.valid_model_id("x" * 65)


def test_write_and_read_entry_roundtrip(tmp_path: Path) -> None:
    entry = models.ModelEntry(
        id="demo-model",
        display_name="演示模型",
        repo="org/demo",
        license="Apache-2.0",
        verified=True,
        capabilities=("embedding",),
        artifacts=[
            models.Artifact(
                id="onnx-fp32",
                format="onnx",
                quantization="fp32",
                files=(models.ModelFile(path="model.onnx", sha256="a" * 64, size=123),),
                min_vram_mb=0,
            )
        ],
        current_artifact="onnx-fp32",
    )
    path = models.write_entry(entry, root=tmp_path)
    assert path == tmp_path / "demo-model" / "manifest.json"
    restored = models.read_entry("demo-model", root=tmp_path)
    assert restored is not None
    assert restored.display_name == "演示模型"
    assert restored.kind == "embedding"
    assert restored.artifact() is not None
    assert restored.artifact().total_bytes == 123


def test_write_entry_rejects_bad_id(tmp_path: Path) -> None:
    entry = models.ModelEntry(id="../escape")
    with pytest.raises(models.CatalogError) as excinfo:
        models.write_entry(entry, root=tmp_path)
    assert excinfo.value.code == "model.invalid_id"


def test_read_entry_returns_none_for_corrupt_manifest(tmp_path: Path) -> None:
    target = models.path_for("broken", root=tmp_path)
    target.dir.mkdir(parents=True)
    target.manifest.write_text("not json", encoding="utf-8")
    assert models.read_entry("broken", root=tmp_path) is None


def test_list_entries_sorted_and_skips_junk(tmp_path: Path) -> None:
    models.write_entry(models.ModelEntry(id="bbb"), root=tmp_path)
    models.write_entry(models.ModelEntry(id="aaa"), root=tmp_path)
    (tmp_path / "not-a-model").mkdir()  # 没有 manifest，不算条目
    items = models.list_entries(root=tmp_path)
    assert [item.id for item in items] == ["aaa", "bbb"]


def test_list_entries_empty_when_root_missing(tmp_path: Path) -> None:
    assert models.list_entries(root=tmp_path / "nope") == []


def test_remove_entry(tmp_path: Path) -> None:
    models.write_entry(models.ModelEntry(id="gone"), root=tmp_path)
    assert models.remove_entry("gone", root=tmp_path) is True
    assert not (tmp_path / "gone").exists()
    assert models.remove_entry("gone", root=tmp_path) is False


def test_artifact_backends_follow_format() -> None:
    """后端由格式决定（S5 §4「四层」），不让人手写。"""
    assert models.Artifact(id="a", format="gguf").backends == ("llama_cpp",)
    assert models.Artifact(id="a", format="onnx").backends == ("onnx_runtime",)
    assert models.Artifact(id="a", format="weird").backends == ()


def test_entry_kind_precedence() -> None:
    assert models.ModelEntry(id="x", capabilities=("chat",)).kind == "chat"
    assert models.ModelEntry(id="x", capabilities=("embedding", "chat")).kind == "embedding"
    assert models.ModelEntry(id="x", capabilities=("decision",)).kind == "decision"


def test_artifact_lookup_falls_back(tmp_path: Path) -> None:
    first = models.Artifact(id="q4", format="gguf")
    second = models.Artifact(id="q8", format="gguf")
    entry = models.ModelEntry(id="m", artifacts=[first, second], current_artifact="q8")
    assert entry.artifact().id == "q8"
    assert entry.artifact("q4").id == "q4"
    assert entry.artifact("missing").id == "q8"
    assert models.ModelEntry(id="empty").artifact() is None


# ---------------------------------------------------------------------------
# 推荐清单
# ---------------------------------------------------------------------------


def test_only_embedding_is_recommended() -> None:
    """S5 §4：本地推荐只做 embedding；chat / 决策 v1.0 不预置。"""
    assert recommended.recommended_for("chat") == []
    assert recommended.recommended_for("decision") == []
    kinds = {item.kind for item in recommended.RECOMMENDED}
    assert kinds == {"embedding"}


def test_granite_is_default_but_not_only() -> None:
    """Granite R2 是推荐默认，不是写死在代码里的唯一模型。"""
    assert recommended.default_embedding().model_id == "granite-embedding-97m-multilingual-r2"
    assert len(recommended.RECOMMENDED) > 1
    assert recommended.find("granite-embedding-311m-multilingual-r2") is not None
    assert recommended.find("nope") is None


def test_recommended_metadata_is_complete() -> None:
    for item in recommended.RECOMMENDED:
        assert item.repo.startswith("ibm-granite/")
        assert item.license == "Apache-2.0"
        assert item.format == "onnx"
        assert item.files, f"{item.model_id} 没声明文件"
        assert item.dimension > 0


def test_quality_tier_declares_effective_dimension() -> None:
    """311M 是 768 原生维度，用 Matryoshka 截到 384：声明的是**截断后**的 384。

    为什么不是 768：建表用的是实际输出维度，写原生维度会让表宽与向量长不一致。
    """
    quality = recommended.find("granite-embedding-311m-multilingual-r2")
    assert quality is not None
    assert quality.dimension == 384
    assert quality.embedding_meta().pooling == "cls"
    assert quality.embedding_meta().max_length == 2048  # 推理上限
    assert quality.embedding_meta().native_context == 32768  # 模型原生上下文


# ---------------------------------------------------------------------------
# 下载（不联网的部分）
# ---------------------------------------------------------------------------


def test_build_url_modelscope_and_huggingface() -> None:
    plan = download.DownloadPlan(repo="ibm-granite/demo", filename="onnx/model.onnx")
    assert download.build_url(plan) == (
        "https://modelscope.cn/models/ibm-granite/demo/resolve/main/onnx/model.onnx"
    )
    hf = download.DownloadPlan(
        repo="ibm-granite/demo", filename="onnx/model.onnx", source="huggingface"
    )
    assert download.build_url(hf) == (
        "https://huggingface.co/ibm-granite/demo/resolve/main/onnx/model.onnx"
    )


def test_build_url_rejects_unknown_source() -> None:
    plan = download.DownloadPlan(repo="a/b", filename="c", source="ftp")
    with pytest.raises(download.DownloadError) as excinfo:
        download.build_url(plan)
    assert excinfo.value.code == "model.unknown_source"


def test_build_url_prefers_mirror() -> None:
    plan = download.DownloadPlan(repo="a/b", filename="c.bin")
    assert download.build_url(plan, mirror="https://mirror.example") == (
        "https://mirror.example/a/b/c.bin"
    )
    templated = download.build_url(plan, mirror="https://m.example/{repo}/{filename}")
    assert templated == "https://m.example/a/b/c.bin"


def test_offline_refuses_download_without_network(tmp_path: Path) -> None:
    plan = download.DownloadPlan(repo="a/b", filename="c.bin")
    with pytest.raises(download.DownloadError) as excinfo:
        download.download(plan, tmp_path / "c.bin", offline=True)
    assert excinfo.value.code == "model.offline"
    assert not (tmp_path / "c.bin").exists()


def test_download_reuses_verified_file(tmp_path: Path) -> None:
    """已下完且校验通过：不再联网（幂等）。"""
    dest = tmp_path / "c.bin"
    dest.write_bytes(b"payload")
    import hashlib

    digest = hashlib.sha256(b"payload").hexdigest()
    plan = download.DownloadPlan(repo="a/b", filename="c.bin", sha256=digest)
    result = download.download(plan, dest)
    assert result["reused"] is True
    assert result["downloaded"] == 0


def test_local_file_info(tmp_path: Path) -> None:
    path = tmp_path / "x.bin"
    path.write_bytes(b"abc")
    info = download.local_file_info(path)
    assert info["size"] == 3
    assert len(info["sha256"]) == 64


def test_local_file_info_missing_file(tmp_path: Path) -> None:
    with pytest.raises(download.DownloadError) as excinfo:
        download.local_file_info(tmp_path / "nope.bin")
    assert excinfo.value.code == "model.not_found"


def test_copy_into_does_not_touch_source(tmp_path: Path) -> None:
    src = tmp_path / "orig.bin"
    src.write_bytes(b"data")
    dest = tmp_path / "models" / "m" / "file.bin"
    result = download.copy_into(src, dest)
    assert src.read_bytes() == b"data"  # 原文件不动
    assert dest.read_bytes() == b"data"
    assert result["size"] == 4


def test_check_space_allows_small_need(tmp_path: Path) -> None:
    ok, _ = download.check_space(tmp_path / "x.bin", 1024)
    assert ok is True
    ok, why = download.check_space(tmp_path / "x.bin", 10**15)
    assert ok is False
    assert "磁盘空间不够" in why


def test_manifest_json_is_stable(tmp_path: Path) -> None:
    """manifest 必须能直接 JSON 序列化（WebUI / CLI 共用）。"""
    models.write_entry(
        models.ModelEntry(
            id="x",
            artifacts=[models.Artifact(id="a", files=(models.ModelFile(path="f"),))],
        ),
        root=tmp_path,
    )
    text = (tmp_path / "x" / "manifest.json").read_text(encoding="utf-8")
    assert json.loads(text)["artifacts"][0]["files"][0]["path"] == "f"
