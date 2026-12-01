"""S5b T8：模型调度（S5 §7 原定范围）。

覆盖：状态机、显存预算与可卸载项、强制加载不记忆、串行 + 有界队列、空闲卸载、崩溃停止重启。
"""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from aris.inference.scheduler import (
    MODE_EXPLICIT,
    MODE_ON_DEMAND,
    STATE_BUSY,
    STATE_READY,
    BudgetExceeded,
    ModelAlreadyLoaded,
    ModelBusy,
    ModelNotLoaded,
    Scheduler,
)


class FakeClient:
    """假 client：只记 close 被调过。"""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeWorker:
    """假 worker：只记 stop 被调过。"""

    def __init__(self) -> None:
        self.stopped = False

    def stop(self) -> bool:
        self.stopped = True
        return True


def make_loader(need_mb: int = 100):
    """造一个记录调用次数的 loader。"""
    calls: list[tuple[str, str]] = []
    made: list[tuple[FakeClient, FakeWorker]] = []

    def loader(model_id: str, artifact_id: str):
        calls.append((model_id, artifact_id))
        client, worker = FakeClient(), FakeWorker()
        made.append((client, worker))
        return client, worker, {"chat": True, "backend": "llama_cpp"}, need_mb

    return loader, calls, made


# ---------------------------------------------------------------------
# 单实例与并存
# ---------------------------------------------------------------------


def test_same_model_second_load_is_rejected() -> None:
    """S5 §7「同一模型单实例」：第二次 load **被拒**，不是静默复用。

    区分开来，页面 / CLI 才不会把「本来就在跑」说成「刚加载成功」。
    """
    loader, calls, _made = make_loader()
    scheduler = Scheduler(loader)
    scheduler.load("m1")
    with pytest.raises(ModelAlreadyLoaded):
        scheduler.load("m1")
    assert len(calls) == 1


def test_different_models_coexist() -> None:
    loader, calls, _made = make_loader()
    scheduler = Scheduler(loader)
    scheduler.load("m1")
    scheduler.load("m2")
    assert len(calls) == 2
    assert set(scheduler.loaded_ids()) == {"m1", "m2"}


def test_unload_stops_worker_and_is_idempotent() -> None:
    loader, _calls, made = make_loader()
    scheduler = Scheduler(loader)
    scheduler.load("m1")
    client, worker = made[0]
    assert scheduler.unload("m1") is True
    assert client.closed and worker.stopped
    assert scheduler.unload("m1") is False


def test_concurrent_load_of_same_model_starts_one_worker() -> None:
    """并发 load 的竞态：worker 只起一个，多起的收掉。"""
    barrier = threading.Barrier(4)
    made: list[tuple[FakeClient, FakeWorker]] = []
    lock = threading.Lock()

    def loader(model_id: str, artifact_id: str):
        barrier.wait(timeout=5)
        client, worker = FakeClient(), FakeWorker()
        with lock:
            made.append((client, worker))
        return client, worker, {"chat": True}, 0

    scheduler = Scheduler(loader)
    results: list[Any] = []

    def run() -> None:
        results.append(scheduler.load("m1"))

    threads = [threading.Thread(target=run) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(scheduler.loaded_ids()) == 1
    assert len({id(model) for model in results}) == 1
    assert len([w for _c, w in made if not w.stopped]) == 1


# ---------------------------------------------------------------------
# 显存预算（S5 §7）
# ---------------------------------------------------------------------


def test_budget_rejects_with_unloadable_list() -> None:
    """不足时**拒绝并列出可卸载项与各自占用**，不自动驱逐。"""
    loader, calls, _made = make_loader(need_mb=100)
    scheduler = Scheduler(loader, vram_budget_mb=150)
    scheduler.load("m1")
    assert len(calls) == 1
    # need_mb 由调用方按 artifact 估算后传入（加载前就要判，不能等加载完）
    with pytest.raises(BudgetExceeded) as excinfo:
        scheduler.load("m2", need_mb=100)
    error = excinfo.value
    assert error.code == "device.oom"
    assert error.unloadable == [{"model": "m1", "vram_mb": 100}]
    # 默认不驱逐：m1 还在
    assert scheduler.loaded_ids() == ["m1"]


def test_budget_zero_means_unlimited() -> None:
    loader, _calls, _made = make_loader(need_mb=999_999)
    scheduler = Scheduler(loader, vram_budget_mb=0)
    scheduler.load("big")
    assert scheduler.loaded_ids() == ["big"]


def test_budget_check_reports_numbers() -> None:
    loader, _calls, _made = make_loader(need_mb=100)
    scheduler = Scheduler(loader, vram_budget_mb=1000)
    scheduler.load("m1")
    okay, detail, unloadable = scheduler.check_budget(200)
    assert okay is True
    assert "1000" in detail and "100" in detail
    assert unloadable == []


# ---------------------------------------------------------------------
# 强制加载：只对当次生效、不记忆
# ---------------------------------------------------------------------


def test_forced_load_bypasses_budget_but_is_not_remembered() -> None:
    """强制加载成功只标 `forced` 供审计；**下一次仍会被预算拦**（S5 §7）。"""
    loader, _calls, _made = make_loader(need_mb=100)
    scheduler = Scheduler(loader, vram_budget_mb=150)
    scheduler.load("m1")
    forced = scheduler.load("m2", need_mb=100, forced=True)
    assert forced.forced is True
    # 不记忆：再加载第三个仍然被拦
    with pytest.raises(BudgetExceeded):
        scheduler.load("m3", need_mb=100)


def test_forced_load_failure_keeps_state() -> None:
    """强制加载失败时保持原状态：已加载的不受影响。"""
    made: list[tuple[FakeClient, FakeWorker]] = []

    def loader(model_id: str, artifact_id: str):
        if model_id == "boom":
            raise RuntimeError("加载失败")
        client, worker = FakeClient(), FakeWorker()
        made.append((client, worker))
        return client, worker, {"chat": True}, 10

    scheduler = Scheduler(loader, vram_budget_mb=1000)
    scheduler.load("ok")
    with pytest.raises(RuntimeError):
        scheduler.load("boom", forced=True)
    assert scheduler.loaded_ids() == ["ok"]


# ---------------------------------------------------------------------
# 并发：串行 + 有界队列
# ---------------------------------------------------------------------


def test_lease_is_serial() -> None:
    """同一模型同一时刻只有一个持有者。"""
    loader, _calls, _made = make_loader()
    scheduler = Scheduler(loader)
    scheduler.load("m1")
    with (
        scheduler.lease("m1", timeout_s=0.1),
        pytest.raises(ModelBusy),
        scheduler.lease("m1", timeout_s=0.05),
    ):
        pass  # pragma: no cover


def test_queue_full_when_too_many_waiters() -> None:
    """排队超过上限直接 `busy.queue_full`，不无限堆积。"""
    loader, _calls, _made = make_loader()
    scheduler = Scheduler(loader, queue_max=2)
    scheduler.load("m1")

    stop = threading.Event()
    lease_started = threading.Event()
    results: list[str] = []

    def hold() -> None:
        with scheduler.lease("m1", timeout_s=5):
            lease_started.set()
            stop.wait(timeout=5)

    holder = threading.Thread(target=hold)
    holder.start()
    assert lease_started.wait(timeout=5)

    def try_lease() -> None:
        try:
            with scheduler.lease("m1", timeout_s=0.2):
                results.append("acquired")
        except ModelBusy as exc:
            results.append(str(exc.code))

    # 两个排队者占满 queue_max=2，第三个应立刻 queue_full
    waiters = [threading.Thread(target=try_lease) for _ in range(2)]
    for thread in waiters:
        thread.start()
    time.sleep(0.05)
    try_lease()
    stop.set()
    holder.join(timeout=5)
    for thread in waiters:
        thread.join(timeout=5)
    assert "busy.queue_full" in results


def test_lease_unknown_model_raises() -> None:
    loader, _calls, _made = make_loader()
    with pytest.raises(ModelNotLoaded), Scheduler(loader).lease("nope"):
        pass  # pragma: no cover


def test_lease_sets_and_clears_busy_state() -> None:
    loader, _calls, _made = make_loader()
    scheduler = Scheduler(loader)
    model = scheduler.load("m1")
    assert model.state == STATE_READY
    with scheduler.lease("m1"):
        assert model.state == STATE_BUSY
    assert model.state == STATE_READY


def test_lease_touches_last_used() -> None:
    loader, _calls, _made = make_loader()
    scheduler = Scheduler(loader, idle_unload_min=10)
    model = scheduler.load("m1")
    before = model.last_used
    time.sleep(0.01)
    with scheduler.lease("m1"):
        pass
    assert model.last_used > before


# ---------------------------------------------------------------------
# 空闲卸载（S5 §7）
# ---------------------------------------------------------------------


def test_idle_unload_only_touches_on_demand() -> None:
    loader, _calls, _made = make_loader()
    scheduler = Scheduler(loader, idle_unload_min=1)
    scheduler.load("warm", mode=MODE_EXPLICIT)
    scheduler.load("demo", mode=MODE_ON_DEMAND)
    removed = scheduler.unload_idle(now=time.monotonic() + 120)
    assert removed == ["demo"]
    assert scheduler.loaded_ids() == ["warm"]


def test_idle_unload_disabled_when_zero() -> None:
    loader, _calls, _made = make_loader()
    scheduler = Scheduler(loader, idle_unload_min=0)
    scheduler.load("demo", mode=MODE_ON_DEMAND)
    assert scheduler.unload_idle(now=time.monotonic() + 10_000) == []


def test_idle_unload_skips_busy_model() -> None:
    loader, _calls, _made = make_loader()
    scheduler = Scheduler(loader, idle_unload_min=1)
    scheduler.load("demo", mode=MODE_ON_DEMAND)
    future = time.monotonic() + 120
    with scheduler.lease("demo"):
        assert scheduler.unload_idle(now=future) == []
    assert scheduler.unload_idle(now=future) == ["demo"]


# ---------------------------------------------------------------------
# 崩溃
# ---------------------------------------------------------------------


def test_note_failure_stops_after_max_attempts() -> None:
    loader, _calls, made = make_loader()
    scheduler = Scheduler(loader)
    scheduler.load("m1")
    assert scheduler.note_failure("m1", max_attempts=3) is True
    assert scheduler.note_failure("m1", max_attempts=3) is True
    assert scheduler.note_failure("m1", max_attempts=3) is False
    assert scheduler.loaded_ids() == []
    assert made[0][1].stopped is True


def test_note_failure_unknown_model_is_false() -> None:
    loader, _calls, _made = make_loader()
    assert Scheduler(loader).note_failure("nope") is False


# ---------------------------------------------------------------------
# 状态与收尾
# ---------------------------------------------------------------------


def test_snapshot_is_json_safe() -> None:
    import json

    loader, _calls, _made = make_loader(need_mb=50)
    scheduler = Scheduler(loader, vram_budget_mb=500, idle_unload_min=10)
    scheduler.load("m1")
    payload = scheduler.snapshot()
    assert payload["budget_mb"] == 500
    assert payload["used_mb"] == 50
    assert payload["models"][0]["model"] == "m1"
    json.dumps(payload, ensure_ascii=False)


def test_shutdown_unloads_everything() -> None:
    loader, _calls, made = make_loader()
    scheduler = Scheduler(loader)
    scheduler.load("m1")
    scheduler.load("m2")
    assert set(scheduler.shutdown()) == {"m1", "m2"}
    assert all(worker.stopped for _client, worker in made)
