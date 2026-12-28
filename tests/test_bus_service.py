"""Service 契约：绑定、幂等、冲突、覆盖与审计。"""

from __future__ import annotations

import pytest

from aris.core import audit
from aris.core.bus import ServiceMissing, reset
from aris.core.bus.store import ready as store_ready


@pytest.fixture(autouse=True)
def _fresh_bus():
    from aris.serve import assemble

    reset()
    yield
    assemble()


def _impl_true() -> bool:
    return True


def _impl_false() -> bool:
    return False


def test_bind_and_call_returns_result_and_sets_bound() -> None:
    assert not store_ready.bound
    store_ready.bind(_impl_true)
    assert store_ready.bound
    assert store_ready() is True


def test_same_impl_rebind_is_idempotent() -> None:
    store_ready.bind(_impl_true)
    store_ready.bind(_impl_true)
    assert store_ready() is True


def test_different_impl_bind_raises() -> None:
    store_ready.bind(_impl_true)
    with pytest.raises(RuntimeError, match="已绑定其他实现"):
        store_ready.bind(_impl_false)


def test_override_restores_previous_binding() -> None:
    store_ready.bind(_impl_true)
    with store_ready.override(_impl_false):
        assert store_ready() is False
    assert store_ready() is True


def test_override_on_unbound_restores_unbound() -> None:
    assert not store_ready.bound
    with store_ready.override(_impl_true):
        assert store_ready() is True
    assert not store_ready.bound
    with pytest.raises(ServiceMissing):
        store_ready()


def test_override_nested_restores_each_layer() -> None:
    store_ready.bind(_impl_true)
    with store_ready.override(_impl_false):
        inner = store_ready.override(_impl_true)
        with inner:
            assert store_ready() is True
        assert store_ready() is False
    assert store_ready() is True


def test_call_audit_records_success_and_failure() -> None:
    store_ready.bind(_impl_true)
    store_ready()

    def _boom() -> bool:
        raise ValueError("boom")

    with store_ready.override(_boom), pytest.raises(ValueError):
        store_ready()

    records = [r for r in audit.query_recent() if r.target == "store.ready"]
    assert [r.ok for r in records[:2]] == [False, True]
    assert records[0].kind == audit.AuditKind.CALL
