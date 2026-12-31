"""S10.6 T3：PG lazy 启动状态机与单飞锁。"""

from __future__ import annotations

import threading

from aris.store.startup import StartupGate, StartupState


def _gate_with(start_fn, *, lazy: bool = True) -> StartupGate:
    gate = StartupGate(start_fn)
    if lazy:
        gate.enable_lazy()
    return gate


def test_gate_disabled_always_ready() -> None:
    """非 lazy 模式恒为 ready，trigger 不生效（既有语义不变）。"""
    gate = _gate_with(lambda: {}, lazy=False)
    assert gate.state == StartupState.READY
    assert gate.trigger() is False
    assert gate.as_dict() == {"enabled": False, "state": "ready", "reason": ""}


def test_concurrent_trigger_only_starts_once() -> None:
    """并发首调由单飞锁保证只起一个后台线程。"""
    entered = threading.Event()
    release = threading.Event()
    calls: list[int] = []
    lock = threading.Lock()

    def _start() -> None:
        with lock:
            calls.append(1)
        entered.set()
        assert release.wait(timeout=5)

    gate = _gate_with(_start)
    assert gate.state == StartupState.IDLE
    results: list[bool] = []
    threads = [threading.Thread(target=lambda: results.append(gate.trigger())) for _ in range(8)]
    for t in threads:
        t.start()
    assert entered.wait(timeout=5)
    for t in threads:
        t.join(timeout=5)
    assert results.count(True) == 1
    assert gate.state == StartupState.STARTING
    release.set()
    gate._thread.join(timeout=5) if gate._thread else None
    assert gate.state == StartupState.READY
    assert len(calls) == 1


def test_failure_records_reason_and_allows_retry() -> None:
    """启动失败落 failed 态与原因，下次 trigger 可重试。"""
    gate = _gate_with(lambda: (_ for _ in ()).throw(RuntimeError("network down")))
    assert gate.trigger() is True
    gate._thread.join(timeout=5) if gate._thread else None
    assert gate.state == StartupState.FAILED
    assert "network down" in gate.reason
    gate._start_fn = lambda: {}
    assert gate.trigger() is True
    gate._thread.join(timeout=5) if gate._thread else None
    assert gate.state == StartupState.READY
