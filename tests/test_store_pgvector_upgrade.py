"""pgvector 版本跟清单对齐：首装 / 升级 / 库内扩展跟上（不连数据库，外部命令全部用假的）。

守的是四件事：

- 已装版本与清单一致时什么都不做（已有环境不受影响）；
- 版本钉变了：实例停着时在起库前就地重新编译；实例在跑则拒绝启动并给出可操作提示
  （`make install` 会替换 `vector.so`，不能换运行中实例的库文件）；
- 起库后把库里的 `vector` 扩展升到已装版本——已有库不会自己跟上 `CREATE EXTENSION`；
- 外部 / 系统 PG 不碰：扩展归管理员管。
"""

from __future__ import annotations

import importlib
from argparse import Namespace
from dataclasses import replace
from pathlib import Path

import pytest

from aris.infra.components import PGVECTOR
from aris.store import PgSource, bootstrap
from aris.store.bootstrap import BootstrapError
from aris.store.pgenv import PgEnv, detect

OLD = "0.8.7"


@pytest.fixture(autouse=True)
def _clean_pg_env(monkeypatch):
    """清掉可能影响探针链的环境变量，保证用例与宿主环境无关。"""
    for key in ("ARIS_PG_BIN", "ARIS_PG_DSN", "ARIS_PG_PORT", "ARIS_PG_USER", "ARIS_PG_DB"):
        monkeypatch.delenv(key, raising=False)


def _env(tmp_path: Path, *, installed: bool = True) -> PgEnv:
    """造一个便携实例的目录骨架；installed 时带 bin/postgres。"""
    if installed:
        bin_dir = tmp_path / "data" / "pg" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        (bin_dir / "postgres").write_text("#!/bin/sh\n", encoding="utf-8")
    return detect(tmp_path / "data")


def _set_installed_version(env: PgEnv, version: str | None) -> None:
    """写 / 删 `vector.control`（已装版本以 `default_version` 为准）。"""
    control = env.prefix / "share" / "extension" / "vector.control"
    if version is None:
        control.unlink(missing_ok=True)
        return
    control.parent.mkdir(parents=True, exist_ok=True)
    control.write_text(f"default_version = '{version}'\n", encoding="utf-8")


class _Runner:
    """假的 `_run`：记录命令，按命令文本里的片段返回预设输出。"""

    def __init__(self, outputs: dict[str, str] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.outputs = outputs or {}

    def __call__(self, cmd: list[str], *, env=None, cwd=None) -> str:
        self.calls.append(cmd)
        text = " ".join(cmd)
        for needle, out in self.outputs.items():
            if needle in text:
                return out
        return ""

    def sql(self) -> list[str]:
        """按执行顺序取出 psql 执行的 SQL（每条命令的最后一个参数）。"""
        return [cmd[-1] for cmd in self.calls if Path(cmd[0]).name == "psql"]


# ---------------------------------------------------------------------------
# 版本探测
# ---------------------------------------------------------------------------


def test_outdated_reports_installed_version(tmp_path: Path) -> None:
    env = _env(tmp_path)

    _set_installed_version(env, PGVECTOR.version)
    assert bootstrap.pgvector_outdated(env) is None

    _set_installed_version(env, OLD)
    assert bootstrap.pgvector_outdated(env) == OLD

    _set_installed_version(env, None)
    assert bootstrap.pgvector_outdated(env) == ""  # PG 在、扩展不在：走同一条补装路径


def test_outdated_ignores_fresh_and_external_instances(tmp_path: Path) -> None:
    fresh = _env(tmp_path, installed=False)
    _set_installed_version(fresh, OLD)
    assert bootstrap.pgvector_outdated(fresh) is None  # 首装归 bootstrap_env 管

    external = replace(_env(tmp_path), source=PgSource.SYSTEM)
    _set_installed_version(external, OLD)
    assert bootstrap.pgvector_outdated(external) is None


# ---------------------------------------------------------------------------
# 环境侧：补装 / 重编译
# ---------------------------------------------------------------------------


def test_ensure_pg_env_skips_when_version_matches(tmp_path, monkeypatch) -> None:
    env = _env(tmp_path)
    _set_installed_version(env, PGVECTOR.version)
    calls: list[str] = []
    monkeypatch.setattr(
        bootstrap, "install_pgvector_from_source", lambda env: calls.append("install")
    )

    bootstrap.ensure_pg_env(env, tmp_path / "mamba")

    assert calls == []


def test_ensure_pg_env_rebuilds_when_version_behind(tmp_path, monkeypatch) -> None:
    env = _env(tmp_path)
    _set_installed_version(env, OLD)
    calls: list[str] = []

    def install(env: PgEnv) -> None:
        calls.append("install")
        _set_installed_version(env, PGVECTOR.version)

    monkeypatch.setattr(bootstrap, "install_pgvector_from_source", install)
    conda: list[str] = []
    monkeypatch.setattr(bootstrap, "_conda_install", lambda *a, **k: conda.append("conda"))

    bootstrap.ensure_pg_env(env, tmp_path / "mamba")

    assert calls == ["install"]
    assert conda == []  # PG 本体还在，升级只重编译扩展


def test_ensure_pg_env_fails_when_install_did_not_take_effect(tmp_path, monkeypatch) -> None:
    env = _env(tmp_path)
    _set_installed_version(env, OLD)
    monkeypatch.setattr(bootstrap, "install_pgvector_from_source", lambda env: None)

    with pytest.raises(BootstrapError, match=r"vector\.control"):
        bootstrap.ensure_pg_env(env, tmp_path / "mamba")


def test_upgrade_pgvector_only_acts_when_behind(tmp_path, monkeypatch) -> None:
    current = _env(tmp_path)
    _set_installed_version(current, PGVECTOR.version)
    monkeypatch.setattr(bootstrap, "ensure_pg_env", lambda *a: pytest.fail("版本一致时不该动环境"))
    bootstrap.upgrade_pgvector(current)

    behind = _env(tmp_path)
    _set_installed_version(behind, OLD)
    ensured: list[PgEnv] = []
    monkeypatch.setattr(bootstrap, "ensure_pg_env", lambda env, mamba: ensured.append(env))
    bootstrap.upgrade_pgvector(behind)
    assert ensured == [behind]


# ---------------------------------------------------------------------------
# 库侧：扩展版本跟上
# ---------------------------------------------------------------------------


def _database_runner(current: str) -> _Runner:
    return _Runner({"SELECT 1 FROM pg_database": "1\n", "SELECT extversion": f"{current}\n"})


def test_ensure_database_upgrades_extension_in_existing_db(tmp_path, monkeypatch) -> None:
    env = _env(tmp_path)
    _set_installed_version(env, PGVECTOR.version)
    run = _database_runner(current=OLD)
    monkeypatch.setattr(bootstrap, "_run", run)

    bootstrap.ensure_database(env)

    sql = run.sql()
    # 顺序：先保证扩展存在 → 读库里版本 → 版本落后才升级
    create = sql.index("CREATE EXTENSION IF NOT EXISTS vector")
    query = sql.index(next(s for s in sql if "SELECT extversion" in s))
    alter = sql.index("ALTER EXTENSION vector UPDATE")
    assert create < query < alter


def test_ensure_database_leaves_matching_extension_alone(tmp_path, monkeypatch) -> None:
    env = _env(tmp_path)
    _set_installed_version(env, PGVECTOR.version)
    run = _database_runner(current=PGVECTOR.version)
    monkeypatch.setattr(bootstrap, "_run", run)

    bootstrap.ensure_database(env)

    assert "ALTER EXTENSION vector UPDATE" not in run.sql()


def test_ensure_database_never_downgrades_extension(tmp_path, monkeypatch) -> None:
    """库里的版本比已装文件新：没有降级脚本，原样留着。"""
    env = _env(tmp_path)
    _set_installed_version(env, OLD)
    run = _database_runner(current=PGVECTOR.version)
    monkeypatch.setattr(bootstrap, "_run", run)

    bootstrap.ensure_database(env)

    assert "ALTER EXTENSION vector UPDATE" not in run.sql()


def test_ensure_database_skips_extension_upgrade_for_external_pg(tmp_path, monkeypatch) -> None:
    env = replace(_env(tmp_path), source=PgSource.SYSTEM)
    _set_installed_version(env, PGVECTOR.version)
    run = _database_runner(current=OLD)
    monkeypatch.setattr(bootstrap, "_run", run)

    bootstrap.ensure_database(env)

    assert "ALTER EXTENSION vector UPDATE" not in run.sql()
    assert not any("SELECT extversion" in s for s in run.sql())


# ---------------------------------------------------------------------------
# 启动路径：serve 与 `aris db start`
# ---------------------------------------------------------------------------


@pytest.fixture
def start_env(tmp_path, monkeypatch):
    """把 `store._start()` 依赖的探测全部换成假的，返回记录调用顺序的列表。"""
    store = importlib.import_module("aris.store")
    env = _env(tmp_path)
    env.pgdata.mkdir(parents=True)
    (env.pgdata / "PG_VERSION").write_text("19\n", encoding="utf-8")
    events: list[str] = []

    monkeypatch.setattr(store, "detect", lambda *a, **k: env)
    monkeypatch.setattr(store, "probe_runnable", lambda env: (True, ""))
    monkeypatch.setattr(store, "probe_relocatable", lambda env: (True, ""))
    monkeypatch.setattr(store, "ownership_error", lambda pgdata: None)
    monkeypatch.setattr(store, "choose_port", lambda env: env)
    monkeypatch.setattr(store, "start", lambda env: events.append("start") or True)
    monkeypatch.setattr(store, "align_user", lambda env: env)
    monkeypatch.setattr(store, "ensure_database", lambda env: events.append("ensure_database"))
    monkeypatch.setattr(store, "_migrate_run", lambda: [])
    monkeypatch.setattr(store, "upgrade_pgvector", lambda env: events.append("upgrade"))
    monkeypatch.setattr(store, "_db_started_by_serve", False)
    return env, events


def test_start_refuses_to_swap_pgvector_under_running_instance(start_env, monkeypatch) -> None:
    store = importlib.import_module("aris.store")
    events = start_env[1]
    monkeypatch.setattr(store, "is_running", lambda env: True)
    monkeypatch.setattr(store, "pgvector_outdated", lambda env: OLD)

    with pytest.raises(BootstrapError, match="aris db stop"):
        store._start()
    assert events == []


def test_start_upgrades_pgvector_before_starting_stopped_instance(start_env, monkeypatch) -> None:
    store = importlib.import_module("aris.store")
    events = start_env[1]
    monkeypatch.setattr(store, "is_running", lambda env: False)
    monkeypatch.setattr(store, "pgvector_outdated", lambda env: OLD)

    result = store._start()

    assert events == ["upgrade", "start", "ensure_database"]
    assert result["started_by_serve"] is True


def test_start_untouched_when_pgvector_is_current(start_env, monkeypatch) -> None:
    store = importlib.import_module("aris.store")
    events = start_env[1]
    monkeypatch.setattr(store, "is_running", lambda env: False)
    monkeypatch.setattr(store, "pgvector_outdated", lambda env: None)

    store._start()

    assert events == ["start", "ensure_database"]


def test_db_start_upgrades_pgvector_then_aligns_extension(tmp_path, monkeypatch) -> None:
    from aris.cli.commands.db import _cmd_db

    env = _env(tmp_path)
    events: list[str] = []
    monkeypatch.setattr("aris.store.pgenv.detect", lambda *a, **k: env)
    monkeypatch.setattr("aris.store.is_running", lambda env: False)
    monkeypatch.setattr("aris.store.bootstrap.pgvector_outdated", lambda env: OLD)
    monkeypatch.setattr(
        "aris.store.bootstrap.upgrade_pgvector", lambda env: events.append("upgrade")
    )
    monkeypatch.setattr("aris.store.choose_port", lambda env: env)
    monkeypatch.setattr("aris.store.start", lambda env: events.append("start") or True)
    monkeypatch.setattr("aris.store.align_user", lambda env: env)
    monkeypatch.setattr("aris.store.bootstrap.ensure_database", lambda env: events.append("align"))

    code = _cmd_db(Namespace(db_command="start", no_probe=False, psql_args=None))

    assert code == 0
    assert events == ["upgrade", "start", "align"]


def test_db_start_untouched_when_pgvector_is_current(tmp_path, monkeypatch) -> None:
    from aris.cli.commands.db import _cmd_db

    env = _env(tmp_path)
    events: list[str] = []
    monkeypatch.setattr("aris.store.pgenv.detect", lambda *a, **k: env)
    monkeypatch.setattr("aris.store.is_running", lambda env: False)
    monkeypatch.setattr("aris.store.bootstrap.pgvector_outdated", lambda env: None)
    monkeypatch.setattr(
        "aris.store.bootstrap.upgrade_pgvector", lambda env: pytest.fail("版本一致时不该重编译")
    )
    monkeypatch.setattr("aris.store.choose_port", lambda env: env)
    monkeypatch.setattr("aris.store.start", lambda env: events.append("start") or True)
    monkeypatch.setattr("aris.store.align_user", lambda env: env)
    monkeypatch.setattr(
        "aris.store.bootstrap.ensure_database", lambda env: pytest.fail("没升级就不必对齐扩展")
    )

    assert _cmd_db(Namespace(db_command="start", no_probe=False, psql_args=None)) == 0
    assert events == ["start"]
