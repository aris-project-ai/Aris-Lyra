"""S1 T7：CMCB 缺失三态。

- 模块没装配 → debug + None；
- 已装配却缺 / core 常驻域 / 前缀拼错 → ServiceMissing；
- 没跑过装配 → None（保守模式）。
"""

from __future__ import annotations

import pytest

from aris.core import ServiceMissing, bus


@pytest.fixture(autouse=True)
def _restore_assembled():
    """每个用例后恢复装配集（其它用例依赖 conftest 的全量装配）。"""
    before = bus.assembled()
    yield
    bus.set_assembled(before)


def test_missing_returns_none_without_assembly() -> None:
    bus.set_assembled(None)
    manager = bus._services.pop("mcp.status", None)
    try:
        assert bus.call("mcp.status") is None
    finally:
        if manager is not None:
            bus.provide("mcp.status", manager)


def test_module_not_assembled_returns_none() -> None:
    bus.set_assembled(frozenset())
    manager = bus._services.pop("mcp.status", None)
    try:
        assert bus.call("mcp.status") is None
    finally:
        if manager is not None:
            bus.provide("mcp.status", manager)


def test_assembled_but_missing_raises() -> None:
    bus.set_assembled(frozenset({"mcp"}))
    manager = bus._services.pop("mcp.status", None)
    try:
        with pytest.raises(ServiceMissing) as exc:
            bus.call("mcp.status")
        assert exc.value.service == "mcp.status"
        assert exc.value.owner == "mcp"
    finally:
        if manager is not None:
            bus.provide("mcp.status", manager)


def test_core_domain_missing_raises() -> None:
    bus.set_assembled(frozenset({"behavior"}))
    with pytest.raises(ServiceMissing):
        bus.call("llm.providers.nope")


def test_unknown_prefix_raises() -> None:
    bus.set_assembled(frozenset({"behavior"}))
    with pytest.raises(ServiceMissing):
        bus.call("nonsense.service")


def test_registered_service_still_works() -> None:
    """已注册的服务照常调用（不受装配集影响）。"""
    bus.set_assembled(frozenset())
    bus.provide("probe.echo", lambda value: value)
    assert bus.call("probe.echo", "ok") == "ok"


def test_set_assembled_roundtrip() -> None:
    bus.set_assembled(frozenset({"store"}))
    assert bus.assembled() == frozenset({"store"})
    bus.set_assembled(None)
    assert bus.assembled() is None


def test_service_owner_reverse_lookup() -> None:
    assert bus.service_owner("store.connect") == "store"
    assert bus.service_owner("knowledge.search") == "knowledge"
    assert bus.service_owner("tools.execute") == "behavior"
    assert bus.service_owner("nonsense.x") is None
