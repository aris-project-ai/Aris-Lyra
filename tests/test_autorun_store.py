"""S11.2 T3：autorun 配置、时区探测与 PG 单表数据层。"""

from __future__ import annotations

import datetime
from contextlib import closing

import pytest
from tzlocal import get_localzone

from aris.autorun import store as autorun_store
from aris.autorun.conf import AutorunConfig, resolve_timezone
from aris.autorun.store import AutorunError
from support.marks import requires_pg


def test_config_defaults() -> None:
    config = AutorunConfig()
    assert config.timezone == ""
    assert config.catch_up_window == 3600
    assert config.max_delay == 600
    assert config.max_tasks_per_cid == 50
    assert config.no_decision_action == "deliver"


def test_resolve_timezone_explicit() -> None:
    assert str(resolve_timezone("America/New_York")) == "America/New_York"
    assert str(resolve_timezone("UTC", task_timezone="Asia/Tokyo")) == "Asia/Tokyo"


def test_resolve_timezone_detects_local() -> None:
    assert str(resolve_timezone()) == str(get_localzone())


def test_resolve_timezone_invalid_warns_and_detects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warnings: list[str] = []
    from aris.autorun import conf as conf_mod

    monkeypatch.setattr(conf_mod.logger, "warning", lambda msg: warnings.append(str(msg)))
    assert str(resolve_timezone("Mars/Olympus")) == str(get_localzone())
    assert any("时区非法" in w for w in warnings)


def test_resolve_timezone_detect_failure_falls_back_to_utc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warnings: list[str] = []
    from aris.autorun import conf as conf_mod

    monkeypatch.setattr(
        conf_mod, "get_localzone", lambda: (_ for _ in ()).throw(RuntimeError("no tz"))
    )
    monkeypatch.setattr(conf_mod.logger, "warning", lambda msg: warnings.append(str(msg)))
    assert str(resolve_timezone()) == "UTC"
    assert any("回退 UTC" in w for w in warnings)


@pytest.fixture()
def pg_tasks(monkeypatch: pytest.MonkeyPatch):
    """重定向 store.connect 到真实 PG 并确保 autorun_tasks 迁移已跑。"""
    from psycopg.rows import dict_row

    from aris.store.db import connect as db_connect
    from aris.store.migrate import run as run_migrations

    def _dict_connect():
        conn = db_connect()
        conn.row_factory = dict_row
        conn.autocommit = True
        return conn

    monkeypatch.setattr(autorun_store, "bus_store_connect", _dict_connect)
    with closing(db_connect()) as conn:
        run_migrations(conn)
    yield
    with closing(_dict_connect()) as conn:
        conn.execute("DELETE FROM " + autorun_store.TASKS_TABLE + " WHERE cid = %s", ("cid-test",))


@requires_pg
def test_task_crud_and_status(pg_tasks) -> None:
    now = datetime.datetime.now(datetime.UTC)
    created = autorun_store.create_task(
        cid="cid-test",
        name="每日问候",
        trigger_type="cron",
        trigger_expr="0 9 * * *",
        payload={"prompt": "早上好"},
        gate="auto",
        created_by="cli",
        next_run_at=now,
    )
    assert created["id"]
    assert created["kind"] == "agent"
    assert created["run_once"] is False
    assert created["status"] == "idle"
    assert created["payload"] == {"prompt": "早上好"}
    assert created["next_run_at"] is not None

    got = autorun_store.get_task(created["id"])
    assert got is not None and got["name"] == "每日问候"
    assert [t["id"] for t in autorun_store.list_tasks(cid="cid-test")] == [created["id"]]
    assert autorun_store.list_tasks(cid="cid-test", created_by="agent") == []

    updated = autorun_store.update_task(created["id"], name="改名", enabled=False)
    assert updated is not None and updated["name"] == "改名" and updated["enabled"] is False
    # 不可变字段被忽略
    assert autorun_store.update_task(created["id"], cid="other")["cid"] == "cid-test"

    assert autorun_store.mark_running(created["id"]) is True
    assert autorun_store.get_task(created["id"])["status"] == "running"

    done = autorun_store.finish_run(
        created["id"], status="idle", next_run_at=now + datetime.timedelta(days=1)
    )
    assert done is not None and done["status"] == "idle" and done["last_error"] is None
    assert autorun_store.delete_task(created["id"]) is True
    assert autorun_store.get_task(created["id"]) is None
    assert autorun_store.delete_task(created["id"]) is False


@requires_pg
def test_once_task_run_once_and_limit(pg_tasks, monkeypatch: pytest.MonkeyPatch) -> None:
    once = autorun_store.create_task(
        cid="cid-test",
        name="闹钟",
        trigger_type="once",
        trigger_expr="2027-01-02T09:00:00+08:00",
        payload={"prompt": "起床"},
    )
    assert once["run_once"] is True

    cfg = AutorunConfig()
    cfg.max_tasks_per_cid = 1
    monkeypatch.setattr(autorun_store, "get_autorun_config", lambda: cfg)
    with pytest.raises(AutorunError, match="上限"):
        autorun_store.create_task(
            cid="cid-test",
            name="超限",
            trigger_type="cron",
            trigger_expr="0 9 * * *",
        )

    with pytest.raises(AutorunError, match="触发类型"):
        autorun_store.create_task(
            cid="cid-test", name="非法", trigger_type="daily", trigger_expr="09:00"
        )


def test_autorun_module_services_declared() -> None:
    import aris.autorun

    assert aris.autorun.REQUIRED_SERVICES
    assert aris.autorun.MIGRATIONS and aris.autorun.MIGRATIONS[0].owner == "autorun"
