"""S11.2 T6：autorun 总线 CRUD 契约与 CLI 分派。"""

from __future__ import annotations

import argparse
from contextlib import closing

import pytest

from aris.autorun import store as autorun_store
from aris.cli.commands.autorun import _cmd_autorun
from aris.service.autorun import status as autorun_status
from aris.service.autorun import (
    tasks_add,
    tasks_enable,
    tasks_list,
    tasks_rm,
    tasks_run,
)
from support.marks import requires_pg


@pytest.fixture()
def pg_cli_tasks(monkeypatch: pytest.MonkeyPatch):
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
        conn.execute("DELETE FROM " + autorun_store.TASKS_TABLE + " WHERE cid = %s", ("cid-cli",))


def test_autorun_cli_contracts_bound() -> None:
    assert tasks_list.bound and tasks_add.bound and tasks_enable.bound
    assert tasks_run.bound and tasks_rm.bound and autorun_status.bound


@requires_pg
def test_contract_crud_and_cli_dispatch(pg_cli_tasks, capsys: pytest.CaptureFixture[str]) -> None:
    task = tasks_add(
        "cid-cli",
        "每日提醒",
        "cron",
        "0 9 * * *",
        prompt="喝水",
        gate="never",
        created_by="cli",
    )
    assert task["created_by"] == "cli" and task["kind"] == "agent"
    assert [t["id"] for t in tasks_list(cid="cid-cli")] == [task["id"]]
    assert tasks_enable(task["id"], False)["enabled"] is False
    assert tasks_list(cid="cid-cli", enabled=True) == []

    # CLI list / enable / rm 分派（经契约）
    assert (
        _cmd_autorun(argparse.Namespace(autorun_command="list", cid="cid-cli", enabled=None)) == 0
    )
    assert task["id"] in capsys.readouterr().out
    assert _cmd_autorun(argparse.Namespace(autorun_command="enable", task_id=task["id"])) == 0
    assert tasks_list(cid="cid-cli", enabled=True)[0]["id"] == task["id"]
    assert _cmd_autorun(argparse.Namespace(autorun_command="rm", task_id=task["id"])) == 0
    assert tasks_list(cid="cid-cli") == []
    assert _cmd_autorun(argparse.Namespace(autorun_command="rm", task_id=task["id"])) == 1
