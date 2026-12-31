"""内核错误码：BusError 兼容 RuntimeError，且各失败场景有稳定点分 code。"""

from __future__ import annotations

import pytest

from aris.core.bus import (
    BindingConflict,
    BusError,
    ContractPathError,
    DuplicateContract,
    OverrideError,
    ServiceMissing,
    event,
    reset,
    service,
)
from aris.service.store import ready as store_ready


@pytest.fixture(autouse=True)
def _fresh_bus():
    from aris.serve import assemble

    reset()
    yield
    assemble()


def _impl() -> bool:
    return True


def _other_impl() -> bool:
    return False


def test_error_codes_are_stable_and_runtime_compatible() -> None:
    assert BusError.__mro__[1] is RuntimeError
    assert BusError.code == "bus.error"
    assert ContractPathError.code == "bus.contract.path"
    assert DuplicateContract.code == "bus.contract.duplicate"
    assert BindingConflict.code == "bus.service.binding_conflict"
    assert OverrideError.code == "bus.service.override_error"
    assert ServiceMissing.code == "bus.service.missing"
    assert all(
        issubclass(cls, BusError)
        for cls in (
            ContractPathError,
            DuplicateContract,
            BindingConflict,
            OverrideError,
            ServiceMissing,
        )
    )


def test_contract_path_error_code() -> None:
    def bad() -> None:
        raise NotImplementedError

    with pytest.raises(ContractPathError, match="必须声明在") as exc:
        service(bad)
    assert exc.value.code == "bus.contract.path"


def test_duplicate_contract_error_code() -> None:
    def ready() -> bool:
        raise NotImplementedError

    ready.__module__ = "aris.service.store"
    with pytest.raises(DuplicateContract, match="重复声明") as exc:
        service(ready)
    assert exc.value.code == "bus.contract.duplicate"


def test_duplicate_event_error_code() -> None:
    def turn_finished(cid: str | None, model_id: str, session_id: str) -> None:
        raise NotImplementedError

    turn_finished.__module__ = "aris.service.chat"
    with pytest.raises(DuplicateContract, match="重复声明") as exc:
        event(turn_finished)
    assert exc.value.code == "bus.contract.duplicate"


def test_binding_conflict_error_code_and_message() -> None:
    store_ready.bind(_impl)
    with pytest.raises(BindingConflict, match="已绑定其他实现") as exc:
        store_ready.bind(_other_impl)
    assert exc.value.code == "bus.service.binding_conflict"


def test_override_error_code_on_reenter() -> None:
    ctx = store_ready.override(_other_impl)
    with ctx:
        with pytest.raises(OverrideError, match="不可重复进入") as exc:
            ctx.__enter__()
        assert exc.value.code == "bus.service.override_error"
    assert not store_ready.bound


def test_service_missing_code_and_message_preserved() -> None:
    with pytest.raises(ServiceMissing, match=r"服务契约 store\.ready 未绑定") as exc:
        store_ready()
    assert exc.value.code == "bus.service.missing"
