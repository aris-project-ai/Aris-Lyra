"""S5b 收尾：日志脱敏 / 引用检查 / 离线 / 校验 / 错误文案。

这些是 DoD 里「不泄漏、不静默」那几条，都是能一句话验证的硬约束。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from aris.i18n import error_text, set_locale
from aris.inference import download as dl
from aris.inference.catalog import models
from aris.infra import logging as aris_logging

# ---------------------------------------------------------------------
# 日志脱敏（S5 §12 / DoD 13）
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "key is sk-abcdef1234567890 here",
        "Authorization: Bearer abc.def-123456789",
        "api_key = supersecretvalue123",
        "api-key: supersecretvalue123",
    ],
)
def test_secrets_are_redacted(raw: str) -> None:
    cleaned = aris_logging.redact(raw)
    assert "[REDACTED]" in cleaned
    assert "supersecret" not in cleaned
    assert "sk-abcdef1234567890" not in cleaned


def test_non_secret_text_untouched() -> None:
    assert aris_logging.redact("模型加载完成，用时 3.7s") == "模型加载完成，用时 3.7s"


def test_long_message_truncated_with_marker() -> None:
    long_text = "x" * 5000
    out = aris_logging.truncate(long_text, limit=100)
    assert len(out) < 200
    assert out.endswith("…[+4900]")


def test_chat_channel_detected() -> None:
    assert aris_logging.is_chat_line("[chat] cid=abc 你好") is True
    assert aris_logging.is_chat_line("[worker] 启动完成") is False


def test_prepare_redacts_then_truncates() -> None:
    out = aris_logging.prepare("sk-" + "a" * 40 + " " + "y" * 5000)
    assert "sk-" not in out
    assert "…[+" in out


# ---------------------------------------------------------------------
# 删除引用检查（plan §4.29）
# ---------------------------------------------------------------------


def test_remove_entry_refuses_when_referenced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """被 `default_embedding_model` 引用时拒绝删除，`--force` 才放行。"""
    models.write_entry(models.ModelEntry(id="demo"), root=tmp_path)
    monkeypatch.setattr(models, "models_root", lambda: tmp_path)
    monkeypatch.setattr(
        "aris.inference.catalog.models.references_to",
        lambda _mid: ["inference.toml 的 default_embedding_model"],
    )
    with pytest.raises(models.CatalogError) as excinfo:
        models.remove_entry("demo")
    assert excinfo.value.code == "model.in_use"
    assert models.remove_entry("demo", force=True) is True


def test_remove_entry_allowed_when_unreferenced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models.write_entry(models.ModelEntry(id="free"), root=tmp_path)
    monkeypatch.setattr(models, "models_root", lambda: tmp_path)
    monkeypatch.setattr("aris.inference.catalog.models.references_to", lambda _mid: [])
    assert models.remove_entry("free") is True


# ---------------------------------------------------------------------
# sha256 校验（S5 §4「下载」）
# ---------------------------------------------------------------------


def test_verify_file_matches(tmp_path: Path) -> None:
    path = tmp_path / "f.bin"
    path.write_bytes(b"hello")
    digest = hashlib.sha256(b"hello").hexdigest()
    okay, _detail = dl.verify_file(path, digest)
    assert okay is True


def test_verify_file_rejects_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "f.bin"
    path.write_bytes(b"hello")
    okay, detail = dl.verify_file(path, "0" * 64)
    assert okay is False
    assert "校验没通过" in detail


def test_verify_file_without_expected_passes(tmp_path: Path) -> None:
    path = tmp_path / "f.bin"
    path.write_bytes(b"hello")
    assert dl.verify_file(path, "")[0] is True


def test_verify_file_missing(tmp_path: Path) -> None:
    assert dl.verify_file(tmp_path / "nope", "0" * 64)[0] is False


def test_recommended_entries_carry_upstream_sha256() -> None:
    """推荐模型必须带上游校验值（否则等于没校验）。"""
    from aris.inference.catalog import recommended

    for item in recommended.RECOMMENDED:
        assert item.sha256, f"{item.model_id} 缺 sha256"
        for filename in item.files:
            assert filename in item.sha256, f"{item.model_id} 的 {filename} 没有校验值"
            assert len(item.sha256[filename]) == 64


# ---------------------------------------------------------------------
# 离线模式（S5 §3）
# ---------------------------------------------------------------------


def test_offline_blocks_runtime_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from aris.inference.runtime import install as install_mod

    class OfflineCfg:
        offline = True
        pip_index = ""

    monkeypatch.setattr("aris.inference.conf.get_inference_config", lambda: OfflineCfg())
    from aris.inference.backends import spec_for

    with pytest.raises(install_mod.ProvisionError) as excinfo:
        install_mod.install_backend(spec_for("onnx_runtime"), variant="cpu", root=tmp_path)
    assert excinfo.value.code == "runtime.offline"


def test_offline_blocks_model_download(tmp_path: Path) -> None:
    plan = dl.DownloadPlan(repo="a/b", filename="c.bin")
    with pytest.raises(dl.DownloadError) as excinfo:
        dl.download(plan, tmp_path / "c.bin", offline=True)
    assert excinfo.value.code == "model.offline"


# ---------------------------------------------------------------------
# 错误文案（AGENTS §1：用户可见文案不硬编码）
# ---------------------------------------------------------------------


def test_error_text_zh() -> None:
    set_locale("zh-CN")
    assert error_text("model.not_found") == "找不到这个模型或模型文件"
    assert "离线" in error_text("runtime.offline")


def test_error_text_en() -> None:
    set_locale("en")
    try:
        assert error_text("model.not_found") == "Model or model file not found"
    finally:
        set_locale("zh-CN")


def test_error_text_falls_back_to_detail() -> None:
    """缺 key 时回退到原文，不能把 key 当成文案给用户看。"""
    set_locale("zh-CN")
    assert error_text("no.such.code", "原始技术细节") == "原始技术细节"


def test_every_inference_error_code_has_text() -> None:
    """每个 `code` 都要有文案，否则界面上会露出 key。"""
    import re

    source_root = Path(__file__).resolve().parents[1] / "src" / "aris" / "inference"
    pattern = re.compile(r'code="([a-z]+\.[a-z_]+)"')
    codes: set[str] = set()
    for path in source_root.rglob("*.py"):
        codes.update(pattern.findall(path.read_text(encoding="utf-8")))
    set_locale("zh-CN")
    missing = [code for code in sorted(codes) if error_text(code) == code]
    assert missing == [], f"缺少错误文案：{missing}"
