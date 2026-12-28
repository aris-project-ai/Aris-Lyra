"""ServiceMissing 与缺失状态：直接调用未绑定契约一律抛错并说明装配状态。"""

from __future__ import annotations

import pytest

from aris.core.bus import ServiceMissing, assembled, reset, set_assembled
from aris.core.bus.store import connect as store_connect


@pytest.fixture(autouse=True)
def _fresh_bus():
    from aris.serve import assemble

    reset()
    yield
    assemble()


def test_unbound_call_when_not_assembled() -> None:
    set_assembled(None)
    with pytest.raises(ServiceMissing) as exc:
        store_connect()
    err = exc.value
    assert err.path == "store.connect"
    assert err.owner == "store"
    assert err.state.startswith("尚未装配")
    assert "store.connect" in str(err)


def test_unbound_call_when_module_disabled() -> None:
    set_assembled(frozenset())
    with pytest.raises(ServiceMissing) as exc:
        store_connect()
    assert exc.value.state == "模块已关闭"


def test_unbound_call_when_module_assembled() -> None:
    set_assembled(frozenset({"store"}))
    with pytest.raises(ServiceMissing) as exc:
        store_connect()
    assert exc.value.state == "模块已装配但契约未绑定"


def test_bound_service_works_regardless_of_assembled() -> None:
    store_connect.bind(lambda: None)
    set_assembled(frozenset())
    assert store_connect() is None


def test_set_assembled_roundtrip() -> None:
    set_assembled(frozenset({"store"}))
    assert assembled() == frozenset({"store"})
    set_assembled(None)
    assert assembled() is None
