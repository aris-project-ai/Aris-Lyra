"""S11.2 T4：autorun 调度器、触发归一、漏跑补偿与冻结（§4.11）。"""

from __future__ import annotations

import datetime
from contextlib import closing
from zoneinfo import ZoneInfo

import pytest

from aris.autorun import scheduler as scheduler_mod
from aris.autorun import store as autorun_store
from aris.autorun.conf import AutorunConfig
from aris.autorun.scheduler import AutorunScheduler
from aris.autorun.triggers import (
    TriggerError,
    build_trigger,
    missed_run,
    next_fire_time,
    normalize_cron,
)
from aris.core.inbound import InboundMessage
from support.marks import requires_pg

TZ = ZoneInfo("Asia/Shanghai")


class FakeScheduler:
    """只记录 job 注册，不真起线程（测试用）。"""

    def __init__(self) -> None:
        self.jobs: dict[str, object] = {}
        self.paused = False
        self.started = False
        self.shutdown_called = False
        self.executors: dict = {}

    def add_job(self, func, *, trigger, args, id, **kw):
        self.jobs[id] = (func, trigger, args, kw)
        return id

    def get_job(self, id):
        return self.jobs.get(id)

    def remove_job(self, id):
        self.jobs.pop(id, None)

    def start(self):
        self.started = True

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def shutdown(self, wait=False):
        self.shutdown_called = True


def test_normalize_cron_weekdays() -> None:
    assert normalize_cron("0 9 * * 0") == "0 9 * * SUN"
    assert normalize_cron("0 9 * * 7") == "0 9 * * SUN"
    assert normalize_cron("0 9 * * 1-5") == "0 9 * * MON-FRI"
    assert normalize_cron("0 9 * * MON,WED") == "0 9 * * MON,WED"
    assert normalize_cron("*/5 9 * * 0,7/1") == "*/5 9 * * SUN,SUN/1"
    with pytest.raises(TriggerError):
        normalize_cron("0 9 * * FOO")


def test_cron_sunday_actually_maps_to_sunday() -> None:
    """APScheduler 3.x 的 0 = 周一，英文 SUN 才是周日（实测守门）。"""
    trigger = build_trigger("cron", "0 9 * * SUN", timezone=TZ)
    nxt = next_fire_time(trigger, now=datetime.datetime(2027, 1, 2, 6, 0, tzinfo=TZ))
    assert nxt.weekday() == 6
    assert nxt.astimezone(TZ).hour == 9 and nxt.astimezone(TZ).minute == 0
    mon = build_trigger("cron", "0 9 * * 1", timezone=TZ)
    assert next_fire_time(mon, now=datetime.datetime(2027, 1, 2, 6, 0, tzinfo=TZ)).weekday() == 0


def test_interval_and_once_triggers() -> None:
    now = datetime.datetime(2027, 1, 2, 6, 0, tzinfo=datetime.UTC)
    assert next_fire_time(
        build_trigger("interval", "60", timezone=TZ, now=now),
        now=now + datetime.timedelta(seconds=1),
    ) == now + datetime.timedelta(minutes=1)
    assert next_fire_time(
        build_trigger("once", "2027-01-03T09:00:00+08:00", timezone=TZ), now=now
    ) == datetime.datetime(2027, 1, 3, 1, 0, tzinfo=datetime.UTC)


def test_missed_run_window() -> None:
    now = datetime.datetime(2027, 1, 2, 6, 0, tzinfo=datetime.UTC)
    assert missed_run(now - datetime.timedelta(seconds=60), now=now, catch_up_window=3600) == (
        True,
        0,
    )
    assert missed_run(now - datetime.timedelta(seconds=7200), now=now, catch_up_window=3600) == (
        False,
        1,
    )
    assert missed_run(now + datetime.timedelta(seconds=60), now=now, catch_up_window=3600) == (
        False,
        0,
    )


@pytest.fixture()
def pg_tasks(monkeypatch: pytest.MonkeyPatch):
    from psycopg.rows import dict_row

    from aris.store.db import connect as db_connect
    from aris.store.migrate import run as run_migrations

    def _dict_connect():
        conn = db_connect()
        conn.row_factory = dict_row
        conn.autocommit = True
        return conn

    monkeypatch.setattr(autorun_store, "bus_store_connect", _dict_connect)
    monkeypatch.setattr(scheduler_mod, "bus_store_connect", _dict_connect)
    with closing(db_connect()) as conn:
        run_migrations(conn)
    yield
    with closing(_dict_connect()) as conn:
        conn.execute("DELETE FROM " + autorun_store.TASKS_TABLE + " WHERE cid = %s", ("cid-sched",))


def _make_scheduler(**kw) -> tuple[AutorunScheduler, FakeScheduler, list[InboundMessage]]:
    fake = FakeScheduler()
    submitted: list[InboundMessage] = []
    cfg = AutorunConfig()
    cfg.timezone = "Asia/Shanghai"
    sched = AutorunScheduler(cfg, submit_fn=submitted.append, scheduler=fake, **kw)
    return sched, fake, submitted


@requires_pg
def test_rebuild_recovers_interrupted_and_schedules(pg_tasks) -> None:
    now = datetime.datetime.now(datetime.UTC)
    task = autorun_store.create_task(
        cid="cid-sched",
        name="周期任务",
        trigger_type="cron",
        trigger_expr="0 9 * * *",
        payload={"prompt": "你好"},
        next_run_at=now + datetime.timedelta(hours=1),
    )
    autorun_store.mark_running(task["id"])
    sched, fake, _ = _make_scheduler()
    assert sched.start() >= 1
    got = autorun_store.get_task(task["id"])
    assert got is not None and got["status"] == "idle"
    assert "中断" in (got["last_error"] or "")
    assert any(task["id"] in job_id for job_id in fake.jobs)
    sched.stop()


@requires_pg
def test_on_due_submits_autorun_message_and_advances(pg_tasks) -> None:
    now = datetime.datetime.now(datetime.UTC)
    due = now - datetime.timedelta(seconds=30)
    task = autorun_store.create_task(
        cid="cid-sched",
        name="周期问候",
        trigger_type="cron",
        trigger_expr="0 9 * * *",
        payload={"prompt": "早安"},
        next_run_at=due,
    )
    sched, _, submitted = _make_scheduler()
    sched.start()
    sched._on_due(task["id"], due)
    assert len(submitted) == 1
    msg = submitted[0]
    assert msg.cid == "cid-sched" and msg.text == "早安"
    assert msg.source == "autorun" and msg.trigger == "autorun" and msg.platform == "frontend"
    got = autorun_store.get_task(task["id"])
    assert got is not None and got["status"] == "idle" and got["next_run_at"] > now
    sched.stop()


@requires_pg
def test_once_task_expires_after_run(pg_tasks) -> None:
    due = datetime.datetime.now(datetime.UTC) - datetime.timedelta(seconds=10)
    task = autorun_store.create_task(
        cid="cid-sched",
        name="一次性闹钟",
        trigger_type="once",
        trigger_expr="2027-01-02T06:00:00+08:00",
        payload={"prompt": "起床"},
        next_run_at=due,
    )
    sched, _, submitted = _make_scheduler()
    sched._on_due(task["id"], due)
    assert len(submitted) == 1 and submitted[0].text == "起床"
    got = autorun_store.get_task(task["id"])
    assert got is not None and got["status"] == "expired" and got["enabled"] is False


@requires_pg
def test_gate_hook_deny_and_failure(pg_tasks) -> None:
    due = datetime.datetime.now(datetime.UTC) - datetime.timedelta(seconds=30)
    task = autorun_store.create_task(
        cid="cid-sched",
        name="门控任务",
        trigger_type="cron",
        trigger_expr="0 9 * * *",
        payload={"prompt": "hi"},
        next_run_at=due,
    )
    sched, _, submitted = _make_scheduler(gate_hook=lambda t: False)
    sched._on_due(task["id"], due)
    assert submitted == []
    assert autorun_store.get_task(task["id"])["status"] == "idle"

    cfg = AutorunConfig()
    cfg.timezone = "Asia/Shanghai"

    def boom(_msg):
        raise RuntimeError("boom")

    fail_sched = AutorunScheduler(cfg, submit_fn=boom, scheduler=FakeScheduler())
    fail_sched._on_due(task["id"], due)
    got = autorun_store.get_task(task["id"])
    assert got["status"] == "failed" and "boom" in (got["last_error"] or "")


@requires_pg
def test_max_delay_drops(pg_tasks) -> None:
    due = datetime.datetime.now(datetime.UTC) - datetime.timedelta(seconds=60)
    task = autorun_store.create_task(
        cid="cid-sched",
        name="超时任务",
        trigger_type="cron",
        trigger_expr="0 9 * * *",
        payload={"prompt": "hi"},
        next_run_at=due,
    )
    cfg = AutorunConfig()
    cfg.timezone = "Asia/Shanghai"
    cfg.max_delay = 10
    submitted: list[InboundMessage] = []
    sched = AutorunScheduler(cfg, submit_fn=submitted.append, scheduler=FakeScheduler())
    sched._on_due(task["id"], due)
    assert submitted == []
    assert autorun_store.get_task(task["id"])["status"] == "idle"


def test_autorun_contracts_bound() -> None:
    import aris.autorun
    from aris.service.autorun import start, status, stop

    aris.autorun.register()
    assert start.bound and stop.bound and status.bound
    info = status()
    assert "started" in info and "enabled_tasks" in info
