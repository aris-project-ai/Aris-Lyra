"""S1 T2：i18n 基建（t() / 语言探测 / 回退 / CLI 中英）。"""

from __future__ import annotations

import argparse

import pytest

from aris import i18n
from aris.cli import _cmd_info


@pytest.fixture(autouse=True)
def _reset_locale(monkeypatch: pytest.MonkeyPatch):
    """每个用例前清掉语言缓存，用例后恢复 zh-CN。"""
    monkeypatch.setattr(i18n, "_current", None, raising=False)
    monkeypatch.setattr(i18n, "_catalogs", {}, raising=False)
    yield
    i18n.set_locale("zh-CN")


def test_detect_locale_prefers_aris_language(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARIS_LANGUAGE", "en")
    monkeypatch.setenv("LANG", "zh_CN.UTF-8")
    assert i18n.detect_locale() == "en"


def test_detect_locale_posix_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ARIS_LANGUAGE", raising=False)
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.setenv("LC_ALL", "zh_CN.UTF-8")
    assert i18n.detect_locale() == "zh-CN"


def test_detect_locale_defaults_to_en(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("ARIS_LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(key, raising=False)
    assert i18n.detect_locale() == "en"


def test_t_returns_translation_per_locale() -> None:
    i18n.set_locale("en")
    assert i18n.t("cli.info.version", version="1.2.3") == "Aris 1.2.3"
    i18n.set_locale("zh-CN")
    assert i18n.t("cli.info.version", version="1.2.3") == "Aris 1.2.3"


def test_t_falls_back_to_zh_cn(monkeypatch: pytest.MonkeyPatch) -> None:
    catalog = {"cli.only.zh": "中文兜底"}
    monkeypatch.setattr(
        i18n, "_load_catalog", lambda locale, ns: catalog if locale == "zh-CN" else {}
    )
    i18n.set_locale("en")
    assert i18n.t("cli.only.zh") == "中文兜底"


def test_t_missing_key_returns_key() -> None:
    i18n.set_locale("zh-CN")
    assert i18n.t("cli.not.a.real.key") == "cli.not.a.real.key"


def test_t_missing_param_keeps_placeholder() -> None:
    i18n.set_locale("zh-CN")
    text = i18n.t("cli.info.data_dir")  # 缺 {path} 与 {source}
    assert "{path}" in text


def test_info_english_output(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    i18n.set_locale("en")
    assert _cmd_info(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "Data dir:" in out
    assert "Modules:" in out
    assert "数据目录:" not in out


def test_info_chinese_output(capsys: pytest.CaptureFixture[str]) -> None:
    i18n.set_locale("zh-CN")
    assert _cmd_info(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "数据目录:" in out
    assert "模块:" in out


def test_locale_catalogs_cover_same_keys() -> None:
    """zh-CN 与 en 的 key 集合必须一致（en 漏翻会在这里暴露）。"""
    for namespace in ("cli", "common", "errors"):
        zh = set(i18n._load_catalog("zh-CN", namespace))
        en = set(i18n._load_catalog("en", namespace))
        assert zh == en, f"{namespace}: zh-only={zh - en} en-only={en - zh}"
