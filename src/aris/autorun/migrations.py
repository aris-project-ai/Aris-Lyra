"""autorun 模块的数据库迁移（S11.2 T3）：单表 + cid。

契约 §4.11：一表存全部任务，cid 决定投递到哪个角色的会话；
保留 `kind` 列但 v1 只 `agent`（`basic` 延后 v1.x，见 todolist）。
"""

from __future__ import annotations

from typing import Any

from ..store.migrate import Migration, register

TASKS_TABLE = "autorun_tasks"
OWNER = "autorun"


def _create_tasks(conn: Any) -> None:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {TASKS_TABLE} (
                id            text        PRIMARY KEY,
                cid           text        NOT NULL,
                name          text        NOT NULL,
                kind          text        NOT NULL DEFAULT 'agent'
                    CHECK (kind IN ('agent', 'basic')),
                trigger_type  text        NOT NULL
                    CHECK (trigger_type IN ('once', 'interval', 'cron')),
                trigger_expr  text        NOT NULL,
                timezone      text        NOT NULL DEFAULT '',
                payload       jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
                gate          text        NOT NULL DEFAULT 'auto'
                    CHECK (gate IN ('never', 'auto', 'always')),
                enabled       boolean     NOT NULL DEFAULT true,
                run_once      boolean     NOT NULL DEFAULT false,
                status        text        NOT NULL DEFAULT 'idle'
                    CHECK (status IN ('idle', 'running', 'failed', 'expired')),
                last_run_at   timestamptz,
                next_run_at   timestamptz,
                last_error    text,
                created_by    text        NOT NULL DEFAULT 'cli'
                    CHECK (created_by IN ('webui', 'cli', 'agent')),
                created_at    timestamptz NOT NULL DEFAULT now(),
                updated_at    timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        cur.execute(f"CREATE INDEX IF NOT EXISTS {TASKS_TABLE}_cid_idx ON {TASKS_TABLE} (cid)")
        cur.execute(
            f"CREATE INDEX IF NOT EXISTS {TASKS_TABLE}_due_idx "
            f"ON {TASKS_TABLE} (enabled, next_run_at)"
        )


MIGRATIONS: list[Migration] = [
    Migration(owner=OWNER, version=1, name="autorun 单表 + cid", up=_create_tasks),
]


def register_migrations() -> None:
    """模块级登记（autorun.register 调用；AGENTS §6 可关模块迁移收进 register）。"""
    register(MIGRATIONS)


__all__ = ["MIGRATIONS", "OWNER", "TASKS_TABLE", "register_migrations"]
