"""总线生命周期：reset、services() 诊断与契约路径唯一性。"""

from __future__ import annotations

import pytest

from aris.core.bus import (
    Event,
    Service,
    ServiceMissing,
    assembled,
    event,
    reset,
    service,
    services,
    set_assembled,
)
from aris.service.store import connect as store_connect
from aris.service.store import ready as store_ready


@pytest.fixture(autouse=True)
def _fresh_bus():
    from aris.serve import assemble

    reset()
    yield
    assemble()


def test_services_lists_declared_contracts_with_owner_and_bound_flag() -> None:
    infos = services()
    by_path = {info.path: info for info in infos}
    assert "store.connect" in by_path
    assert by_path["store.connect"].owner == "store"
    assert by_path["store.connect"].bound is False
    store_connect.bind(lambda: None)
    assert {i.path: i for i in services()}["store.connect"].bound is True


def test_services_includes_behavior_and_core_domains() -> None:
    paths = {info.path for info in services()}
    assert "core.http.request" in paths
    assert "core.config.items" in paths
    assert "behavior.tools.knowledge.ai_tools" in paths
    assert "platforms.accounts" in paths
    assert all(path == path.lower() for path in paths)


def test_reset_clears_bindings_and_assembled() -> None:
    store_ready.bind(lambda: True)
    set_assembled(frozenset({"store"}))
    reset()
    assert assembled() is None
    assert not store_ready.bound
    assert all(not info.bound for info in services())


def test_duplicate_declaration_raises() -> None:
    def connect() -> object:
        raise NotImplementedError

    connect.__name__ = "connect"
    connect.__module__ = "aris.service.store"
    with pytest.raises(RuntimeError, match="重复声明"):
        service(connect)


def test_duplicate_event_declaration_raises() -> None:
    def turn_finished(cid: str | None, model_id: str, session_id: str) -> None:
        raise NotImplementedError

    turn_finished.__name__ = "turn_finished"
    turn_finished.__module__ = "aris.service.chat"
    with pytest.raises(RuntimeError, match="重复声明"):
        event(turn_finished)


def test_contract_must_live_under_bus_package() -> None:
    def not_a_contract() -> None:
        raise NotImplementedError

    with pytest.raises(RuntimeError, match="必须声明在"):
        service(not_a_contract)
    with pytest.raises(RuntimeError, match="必须声明在"):
        event(not_a_contract)


def test_unresolvable_contract_still_raises_service_missing() -> None:
    reset()
    set_assembled(frozenset())
    with pytest.raises(ServiceMissing):
        store_connect()


def test_service_and_event_objects_are_exported() -> None:
    assert Service is not None and Event is not None


def test_paths_derived_and_accessible_via_service_package() -> None:
    """服务 / 事件路径由声明模块 + 函数名自动派生，并可从 service 包按路径访问。"""
    from aris import service
    from aris.service.chat import turn_finished
    from aris.service.memory.entries import search

    assert store_connect.path == "store.connect"
    assert search.path == "memory.entries.search"
    assert turn_finished.path == "chat.turn_finished"
    assert service.store.connect is store_connect
    assert service.memory.entries.search is search
