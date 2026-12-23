"""密钥读取：结构化 `secrets.toml` + `--secrets-overlay` 调试覆盖。

守两件事：值不写进环境变量；overlay 只传路径、深合并后覆盖同名键。
"""

from __future__ import annotations

import pytest

from aris.infra import settings


@pytest.fixture(autouse=True)
def _clean_cache():
    settings.set_secrets_overlay(None)
    yield
    settings.set_secrets_overlay(None)


def test_secret_reads_nested_sections_and_overlay(monkeypatch, tmp_path) -> None:
    base = {
        "llm": {"deepseek": {"api_key": "base", "timeout": "10"}},
        "webui": {"password_hash": "hash"},
    }
    monkeypatch.setattr(settings, "_read_toml", lambda name: base if name == "secrets.toml" else {})
    settings.load_secrets.cache_clear()

    assert settings.secret("llm", "deepseek", "api_key") == "base"
    assert settings.has_secret("webui", "password_hash")
    assert settings.secret("llm", "missing", "api_key") is None
    assert settings.secret("llm", "deepseek") is None  # 表节点不是值

    overlay = tmp_path / "overlay.toml"
    overlay.write_text('[llm.deepseek]\napi_key = "debug"\n', encoding="utf-8")
    settings.set_secrets_overlay(overlay)
    assert settings.secret("llm", "deepseek", "api_key") == "debug"
    assert settings.secret("llm", "deepseek", "timeout") == "10"  # 未写的键保留
    assert settings.secrets_overlay() == overlay


def test_bad_overlay_falls_back_with_warning(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings, "_read_toml", lambda name: {"llm": {"x": {"api_key": "base"}}})
    settings.load_secrets.cache_clear()
    overlay = tmp_path / "bad.toml"
    overlay.write_text("not = [toml", encoding="utf-8")
    settings.set_secrets_overlay(overlay)
    assert settings.secret("llm", "x", "api_key") == "base"


def test_cli_accepts_secrets_overlay() -> None:
    from aris.cli.parser import build_parser

    parser, _ = build_parser()
    args = parser.parse_args(["--secrets-overlay", "/tmp/debug.toml", "info"])
    assert args.secrets_overlay == "/tmp/debug.toml"
    assert args.command == "info"


def test_loading_settings_does_not_export_secrets(monkeypatch) -> None:
    """secrets.toml 的值只经 secret() 读取，绝不写进 os.environ（子进程也就拿不到）。"""
    import os

    monkeypatch.setattr(
        settings,
        "_read_toml",
        lambda name: {"llm": {"x": {"api_key": "very-secret"}}} if name == "secrets.toml" else {},
    )
    settings.load_secrets.cache_clear()
    settings._load_config_into_environ()
    assert "llm" not in os.environ
    assert "very-secret" not in os.environ.values()
