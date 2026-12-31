"""回归：DSN 变化时 get_pool() 调 close_pool() 不得自死锁。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from aris.store import pool


def test_get_pool_rebuild_on_dsn_change_does_not_deadlock(monkeypatch: pytest.MonkeyPatch) -> None:
    """get_pool() 在 DSN 变化时重建池，不会因二次获取 _lock 卡死。"""
    created: list[str] = []

    def _create(env) -> object:
        created.append(env.dsn)
        return SimpleNamespace(close=lambda timeout=0: None)

    monkeypatch.setattr(pool, "_create", _create)
    monkeypatch.setattr(pool, "detect", lambda: SimpleNamespace(dsn="postgresql://u@127.0.0.1:1/a"))
    try:
        first = pool.get_pool()
        monkeypatch.setattr(
            pool, "detect", lambda: SimpleNamespace(dsn="postgresql://u@127.0.0.1:2/a")
        )
        second = pool.get_pool()
        assert first is not second
        assert len(created) == 2
    finally:
        pool._pool = None
        pool._pool_dsn = None
