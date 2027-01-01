"""autorun 数据访问层（PG 单表唯一真相，§4.11）。

所有时间入参 / 返回统一 UTC aware；展示按任务时区在 CLI / WebUI 做。
"""

from __future__ import annotations

import datetime
import json
import uuid
from datetime import UTC
from typing import Any

from psycopg.rows import dict_row

from aris.service.store import connect as bus_store_connect

from .conf import get_autorun_config, utc_now
from .migrations import TASKS_TABLE

# 允许 update 的字段白名单（不接受 id / cid / created_at / created_by 变更）
_UPDATABLE = frozenset(
    {
        "name",
        "trigger_type",
        "trigger_expr",
        "timezone",
        "payload",
        "gate",
        "enabled",
        "run_once",
        "status",
        "last_run_at",
        "next_run_at",
        "last_error",
    }
)


class AutorunError(RuntimeError):
    """任务操作失败（可展示给用户）。"""


def _as_utc(value: datetime.datetime | None) -> datetime.datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def list_tasks(
    *,
    cid: str | None = None,
    created_by: str | None = None,
    enabled: bool | None = None,
    limit: int = 200,
) -> list[dict]:
    """按条件列任务（按 next_run_at 空值在后、时间升序，再按 created_at）。"""
    clauses: list[str] = []
    params: list[Any] = []
    if cid is not None:
        clauses.append("cid = %s")
        params.append(cid)
    if created_by is not None:
        clauses.append("created_by = %s")
        params.append(created_by)
    if enabled is not None:
        clauses.append("enabled = %s")
        params.append(enabled)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = (
        f"SELECT * FROM {TASKS_TABLE}{where}"
        " ORDER BY (next_run_at IS NULL), next_run_at ASC, created_at ASC LIMIT %s"
    )
    params.append(max(1, limit))
    with bus_store_connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, tuple(params))
        return [dict(r) for r in cur.fetchall()]


def get_task(task_id: str) -> dict | None:
    with bus_store_connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(f"SELECT * FROM {TASKS_TABLE} WHERE id = %s", (task_id,))
        row = cur.fetchone()
    return dict(row) if row else None


def create_task(
    *,
    cid: str,
    name: str,
    trigger_type: str,
    trigger_expr: str,
    payload: dict | None = None,
    timezone: str = "",
    gate: str = "auto",
    enabled: bool = True,
    run_once: bool = False,
    created_by: str = "cli",
    next_run_at: datetime.datetime | None = None,
    task_id: str | None = None,
) -> dict:
    """插入一条任务；校验 kind=agent / 每 cid 上限。"""
    if trigger_type not in ("once", "interval", "cron"):
        raise AutorunError(f"未知触发类型：{trigger_type}（只支持 once / interval / cron）")
    if gate not in ("never", "auto", "always"):
        raise AutorunError(f"未知门控档位：{gate}（只支持 never / auto / always）")
    if created_by not in ("webui", "cli", "agent"):
        raise AutorunError(f"未知创建来源：{created_by}")
    if not cid.strip() or not name.strip() or not trigger_expr.strip():
        raise AutorunError("cid / name / trigger_expr 不能为空")
    tid = task_id or uuid.uuid4().hex[:12]
    now = utc_now()
    with (
        bus_store_connect() as conn,
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as cur,
    ):
        cur.execute(f"SELECT count(*) AS n FROM {TASKS_TABLE} WHERE cid = %s", (cid,))
        count_row = cur.fetchone()
        count = int(count_row["n"]) if count_row else 0
        cap = get_autorun_config().max_tasks_per_cid
        if count >= cap:
            raise AutorunError(f"该角色任务数已达上限（{cap}），请先删除旧任务")
        cur.execute(
            f"""
            INSERT INTO {TASKS_TABLE}
                (id, cid, name, kind, trigger_type, trigger_expr, timezone, payload,
                 gate, enabled, run_once, status, next_run_at, created_by, created_at, updated_at)
            VALUES (%s, %s, %s, 'agent', %s, %s, %s, %s::jsonb,
                    %s, %s, %s, 'idle', %s, %s, %s, %s)
            """,
            (
                tid,
                cid,
                name.strip(),
                trigger_type,
                trigger_expr.strip(),
                timezone,
                json.dumps(payload or {}, ensure_ascii=False),
                gate,
                enabled,
                run_once or trigger_type == "once",
                _as_utc(next_run_at),
                created_by,
                now,
                now,
            ),
        )
        cur.execute(f"SELECT * FROM {TASKS_TABLE} WHERE id = %s", (tid,))
        row = cur.fetchone()
        assert row is not None
        return dict(row)


def update_task(task_id: str, **fields: Any) -> dict | None:
    """按白名单更新字段（自动刷新 updated_at）。"""
    clean = {k: v for k, v in fields.items() if k in _UPDATABLE}
    if not clean:
        return get_task(task_id)
    if "next_run_at" in clean:
        clean["next_run_at"] = _as_utc(clean["next_run_at"])
    if "last_run_at" in clean:
        clean["last_run_at"] = _as_utc(clean["last_run_at"])
    clean["updated_at"] = utc_now()
    sets = ", ".join(f"{k} = %s" for k in clean)
    sql = f"UPDATE {TASKS_TABLE} SET {sets} WHERE id = %s RETURNING *"
    with (
        bus_store_connect() as conn,
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as cur,
    ):
        cur.execute(sql, (*clean.values(), task_id))
        row = cur.fetchone()
    return dict(row) if row else None


def delete_task(task_id: str) -> bool:
    with (
        bus_store_connect() as conn,
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as cur,
    ):
        cur.execute(f"DELETE FROM {TASKS_TABLE} WHERE id = %s", (task_id,))
        return cur.rowcount > 0


def mark_running(task_id: str) -> bool:
    """调度器领取任务（status=running + last_run_at=now）。"""
    with (
        bus_store_connect() as conn,
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as cur,
    ):
        cur.execute(
            f"UPDATE {TASKS_TABLE} SET status = 'running', last_run_at = %s,"
            " last_error = NULL, updated_at = %s WHERE id = %s",
            (utc_now(), utc_now(), task_id),
        )
        return cur.rowcount > 0


def finish_run(
    task_id: str,
    *,
    status: str = "idle",
    next_run_at: datetime.datetime | None = None,
    last_error: str | None = None,
    disable: bool = False,
) -> dict | None:
    """一次执行结束：写状态 / 下次触发 / 错误；不自动重试。"""
    return update_task(
        task_id,
        status=status,
        next_run_at=next_run_at,
        last_error=last_error,
        enabled=not disable,
    )


__all__ = [
    "AutorunError",
    "create_task",
    "delete_task",
    "finish_run",
    "get_task",
    "list_tasks",
    "mark_running",
    "update_task",
]
