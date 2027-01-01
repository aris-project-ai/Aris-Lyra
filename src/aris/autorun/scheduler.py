"""autorun 调度器（§4.11）：APScheduler 仅作触发器，PG 单表唯一真相。

启动 / 解冻时按 PG 的 next_run_at 重建内存中的一次性触发器；漏跑只补最近一次，
超出 catch_up_window 只重算下次并记日志；到期经 chat.submit 投递到该 cid 串行队列，
排队超 max_delay 丢弃，失败写 last_error 不自动重试。
"""

from __future__ import annotations

import datetime
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.base import BaseScheduler
from apscheduler.triggers.date import DateTrigger
from loguru import logger
from psycopg.rows import dict_row

from aris.core.inbound import InboundMessage
from aris.service.chat import submit as bus_chat_submit
from aris.service.store import connect as bus_store_connect

from . import store as autorun_store
from .conf import AutorunConfig, get_autorun_config, resolve_timezone, utc_now
from .migrations import TASKS_TABLE
from .triggers import TriggerError, build_trigger, missed_run, next_fire_time

# T5 注入的决策门：返回 False = 本次不执行（正常结果，不是失败）
GateHook = Callable[[dict], bool]


class AutorunScheduler:
    """进程级调度器；所有持久化状态都来自 PG，内存中只存待触发的一次性 timer。"""

    def __init__(
        self,
        config: AutorunConfig | None = None,
        *,
        submit_fn: Callable[[InboundMessage], Any] | None = None,
        gate_hook: GateHook | None = None,
        scheduler: BaseScheduler | None = None,
    ) -> None:
        self.config = config or get_autorun_config()
        self._submit = submit_fn or bus_chat_submit
        self._gate_hook = gate_hook
        self._sched = scheduler or BackgroundScheduler(timezone=UTC)
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="autorun")
        self._lock = threading.RLock()
        self._frozen = False
        self._started = False
        self._job_ids: set[str] = set()

    @property
    def is_started(self) -> bool:
        return self._started

    def set_gate_hook(self, hook: GateHook | None) -> None:
        """注入决策门控（T5；None = 直接投递）。"""
        with self._lock:
            self._gate_hook = hook

    # ---- 生命周期 ----

    def start(self) -> int:
        """启动并重建全部启用的任务；返回重建条数。"""
        with self._lock:
            if self._started:
                return len(self._job_ids)
            self._started = True
            self._sched.executors = {"default": self._executor}
            count = self.rebuild()
            self._sched.start()
            return count

    def stop(self) -> None:
        """停触发器与执行线程池（幂等）。"""
        with self._lock:
            if not self._started:
                return
            self._started = False
            self._sched.shutdown(wait=False)
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._job_ids.clear()

    def freeze(self) -> None:
        """system.freeze：暂停触发器（冻结期到期按解冻后的漏跑规则处理）。"""
        with self._lock:
            self._frozen = True
            if self._started:
                self._sched.pause()

    def thaw(self) -> None:
        """system.thaw：恢复并重算（漏跑只补最近一次）。"""
        with self._lock:
            self._frozen = False
            if self._started:
                self._sched.resume()
                self.rebuild()

    # ---- 重建与触发注册 ----

    def rebuild(self) -> int:
        """从 PG 重建一次性触发器；遗留 running 视为中断。"""
        with self._lock:
            self._recover_interrupted()
            tasks = autorun_store.list_tasks(enabled=True, limit=10000)
            self._clear_jobs()
            now = utc_now()
            rebuilt = 0
            for task in tasks:
                try:
                    if self._rebuild_one(task, now):
                        rebuilt += 1
                except (TriggerError, ValueError, KeyError) as exc:
                    logger.warning(f"autorun 任务 {task['id']} 重建失败（{task['name']}）：{exc}")
                    autorun_store.finish_run(
                        task["id"], status="failed", last_error=f"触发表达式非法：{exc}"
                    )
            return rebuilt

    def _recover_interrupted(self) -> None:
        with (
            bus_store_connect() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as cur,
        ):
            cur.execute(f"SELECT id, name FROM {TASKS_TABLE} WHERE status = 'running'")
            rows = cur.fetchall()
            if rows:
                cur.execute(
                    f"UPDATE {TASKS_TABLE} SET status = 'idle',"
                    " last_error = '进程在任务执行中退出，视为中断', updated_at = %s"
                    " WHERE status = 'running'",
                    (utc_now(),),
                )
        for row in rows:
            logger.warning(f"autorun 遗留 running 视为中断（{row['id']}）：{row['name']}")

    def _clear_jobs(self) -> None:
        for job_id in list(self._job_ids):
            if self._sched.get_job(job_id) is not None:
                self._sched.remove_job(job_id)
        self._job_ids.clear()

    def _rebuild_one(self, task: dict, now: datetime.datetime) -> bool:
        tz = resolve_timezone(self.config.timezone, task_timezone=task.get("timezone", ""))
        trigger = build_trigger(
            task["trigger_type"],
            task["trigger_expr"],
            timezone=tz,
            last_run_at=task.get("last_run_at"),
            now=now,
        )
        scheduled = task.get("next_run_at")
        if scheduled is None:
            due = next_fire_time(trigger, now=now)
            autorun_store.update_task(task["id"], next_run_at=due)
            self._add_job(task["id"], due)
            return True
        should_catch, dropped = missed_run(
            scheduled, now=now, catch_up_window=self.config.catch_up_window
        )
        if dropped:
            logger.warning(
                f"autorun 漏跑超出补偿窗口（{self.config.catch_up_window}s），"
                f"丢弃 {dropped} 次（task={task['id']} {task['name']}）"
            )
            due = next_fire_time(trigger, now=now)
            autorun_store.update_task(task["id"], next_run_at=due)
            self._add_job(task["id"], due)
            return True
        if should_catch:
            # 只补最近一次；把 PG 的 next_run_at 推进到 future（本轮 due 仍用原时间点）
            due = next_fire_time(trigger, now=now)
            autorun_store.update_task(task["id"], next_run_at=due)
            self._add_job(task["id"], scheduled.astimezone(UTC))
            return True
        self._add_job(task["id"], scheduled.astimezone(UTC))
        return True

    def _add_job(self, task_id: str, due: datetime.datetime) -> None:
        job_id = f"autorun:{task_id}:{due.isoformat()}"
        if job_id in self._job_ids:
            return
        self._sched.add_job(
            self._on_due,
            trigger=DateTrigger(run_date=due, timezone=UTC),
            args=(task_id, due),
            id=job_id,
            misfire_grace_time=self.config.catch_up_window,
            coalesce=True,
            max_instances=1,
            replace_existing=False,
        )
        self._job_ids.add(job_id)

    # ---- 到期执行 ----

    def _on_due(self, task_id: str, scheduled_at: datetime.datetime) -> None:
        """到期回调（APScheduler worker 线程）；异常一律写 last_error，不自动重试。"""
        with self._lock:
            job_id = f"autorun:{task_id}:{scheduled_at.isoformat()}"
            self._job_ids.discard(job_id)
            if self._frozen:
                return
            task = autorun_store.get_task(task_id)
            if task is None or not task["enabled"]:
                return
            now = utc_now()
            lag = (now - scheduled_at.astimezone(UTC)).total_seconds()
            if lag > self.config.max_delay:
                logger.warning(
                    f"autorun 排队超时丢弃（task={task_id}，{lag:.0f}s > {self.config.max_delay}s）"
                )
                self._advance(
                    task,
                    status="expired" if task["trigger_type"] == "once" else "idle",
                    disable=task["trigger_type"] == "once",
                )
                return
            self._execute(task, scheduled_at)

    def run_now(self, task_id: str) -> dict:
        """CLI 立即执行一次（与到期同路径，不受 max_delay / 冻结影响）。"""
        with self._lock:
            task = autorun_store.get_task(task_id)
            if task is None:
                raise KeyError(f"任务不存在：{task_id}")
            if not task["enabled"]:
                raise RuntimeError(f"任务未启用：{task_id}")
            self._execute(task, utc_now())
            return autorun_store.get_task(task_id) or task

    def _execute(self, task: dict, scheduled_at: datetime.datetime) -> None:
        """领取 → 决策门控 → 投递 → 推进；失败写 last_error 不自动重试。"""
        task_id = task["id"]
        try:
            autorun_store.mark_running(task_id)
            allowed = True if self._gate_hook is None else bool(self._gate_hook(task))
            if allowed:
                self._submit(self._message(task, scheduled_at))
            else:
                logger.info(f"autorun 决策判「不执行」（task={task_id} {task['name']}）")
            self._advance(task)
        except Exception as exc:  # noqa: BLE001 —— 失败写 last_error，不自动重试
            logger.error(f"autorun 执行失败（task={task_id}）：{type(exc).__name__}: {exc}")
            self._advance(task, status="failed", last_error=f"{type(exc).__name__}: {exc}")

    def _advance(
        self,
        task: dict,
        *,
        status: str = "idle",
        last_error: str | None = None,
        disable: bool = False,
    ) -> None:
        """推进 next_run_at；一次性任务跑完置 expired 并关闭。"""
        now = utc_now()
        if task["trigger_type"] == "once" or disable:
            autorun_store.finish_run(
                task["id"],
                status=status if status == "failed" else "expired",
                next_run_at=None,
                last_error=last_error,
                disable=True,
            )
            return
        tz = resolve_timezone(self.config.timezone, task_timezone=task.get("timezone", ""))
        try:
            trigger = build_trigger(
                task["trigger_type"],
                task["trigger_expr"],
                timezone=tz,
                last_run_at=now,
                now=now,
            )
            next_at = next_fire_time(trigger, now=now)
        except (TriggerError, ValueError, KeyError) as exc:
            status = "failed"
            last_error = f"下次触发计算失败：{exc}"
            next_at = None
        autorun_store.finish_run(
            task["id"], status=status, next_run_at=next_at, last_error=last_error
        )
        if next_at is not None and not self._frozen and self._started:
            self._add_job(task["id"], next_at)

    def _message(self, task: dict, scheduled_at: datetime.datetime) -> InboundMessage:
        """到期投递：独立 source=autorun、trigger=autorun，不伪装用户消息。"""
        payload = task.get("payload") or {}
        prompt = payload.get("prompt") or task["name"]
        return InboundMessage(
            cid=task["cid"],
            platform="frontend",
            account_id="autorun",
            chat_id="autorun",
            chat_type="frontend",
            chat_label="autorun",
            sender_id="autorun",
            sender_label="Aris",
            event_id=f"autorun:{task['id']}:{scheduled_at.isoformat()}",
            text=str(prompt),
            source="autorun",
            trigger="autorun",
        )


_scheduler: AutorunScheduler | None = None
_instance_lock = threading.Lock()


def get_scheduler() -> AutorunScheduler:
    global _scheduler
    with _instance_lock:
        if _scheduler is None:
            _scheduler = AutorunScheduler()
        return _scheduler


def reset_scheduler() -> None:
    """测试隔离 / 模块重载：停掉并清空单例。"""
    global _scheduler
    with _instance_lock:
        if _scheduler is not None:
            _scheduler.stop()
            _scheduler = None


__all__ = ["AutorunScheduler", "GateHook", "get_scheduler", "reset_scheduler"]
