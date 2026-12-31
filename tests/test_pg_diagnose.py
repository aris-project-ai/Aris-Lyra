"""S11.1 T3：PG 来源诊断、来源开关与可操作提示。"""

from __future__ import annotations

from pathlib import Path

import pytest

from aris.infra.components import PGVECTOR, POSTGRESQL
from aris.store import pg_diagnose as diag
from aris.store.pgenv import _source_mode
from aris.webui.routes._pg_hint import friendly_pg_error


def test_major_parsing() -> None:
    """版本号解析兼容 postgres --version 与纯数字。"""
    assert diag._major("postgres (PostgreSQL) 19.0") == "19"
    assert diag._major("17.4") == "17"
    assert diag._major("") == ""


def test_source_mode_env_overrides_toml(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """ARIS_PG_SOURCE 优先于 store.toml [pg].source。"""
    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))
    from aris.infra import paths
    from aris.infra.toml import config_path

    paths.seed_config()
    target = config_path("store.toml")
    assert target is not None
    target.write_text('[pg]\nsource = "project"\n', encoding="utf-8")
    monkeypatch.delenv("ARIS_PG_SOURCE", raising=False)
    assert _source_mode() == "project"
    monkeypatch.setenv("ARIS_PG_SOURCE", "system")
    assert _source_mode() == "system"


def test_select_project_source_writes_toml(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """点「安装便携版」固定 [pg].source=project，不碰 pgdata。"""
    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))
    from aris.infra import paths
    from aris.infra.toml import config_path

    paths.seed_config()
    target = config_path("store.toml")
    assert target is not None
    target.write_text("pool_max = 8\n", encoding="utf-8")
    (tmp_path / "pgdata").mkdir()
    (tmp_path / "pgdata" / "PG_VERSION").write_text("19\n", encoding="utf-8")
    diag.PortableInstaller._select_project_source()
    assert "[pg]" in target.read_text(encoding="utf-8")
    assert 'source = "project"' in target.read_text(encoding="utf-8")
    assert (tmp_path / "pgdata" / "PG_VERSION").read_text(encoding="utf-8") == "19\n"


def test_diagnose_reports_unsatisfied_system(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """系统 PG 不满足时不自动下载，给出安装 / 升级提示。"""
    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ARIS_PG_SOURCE", "system")
    from aris.infra import paths
    from aris.infra.toml import config_path

    paths.seed_config()
    target = config_path("store.toml")
    assert target is not None
    target.write_text('[pg]\nsource = "system"\n', encoding="utf-8")
    monkeypatch.setattr("aris.store._ready", lambda: False)
    monkeypatch.setattr(diag, "_system_pg_major", lambda env: "17")
    monkeypatch.setattr(diag, "_system_vector_version", lambda: "")
    state = diag.pg_diagnose()
    assert state["ready"] is False
    assert "17" in state["reason"]
    assert POSTGRESQL.version in state["hint"]
    assert PGVECTOR.version in state["hint"]
    assert "安装便携版" in state["hint"]
    assert state["install"]["running"] is False


def test_friendly_pg_error() -> None:
    """连接异常换成系统优先 + 按钮提示，普通异常原样返回。"""
    text = friendly_pg_error("StoreUnavailable: database not running")
    assert "安装便携版" in text
    assert friendly_pg_error("名字格式错误") == "名字格式错误"
