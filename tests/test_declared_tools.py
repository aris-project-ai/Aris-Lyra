"""`.ai_tools` 声明契约与探询收编的回归用例。"""

from __future__ import annotations

from contextlib import ExitStack
from typing import Any

from aris.behavior.registry import ToolRegistry, register_declared_tools
from aris.core.bus.behavior.tools import knowledge as knowledge_contract
from aris.core.bus.behavior.tools import mcp as mcp_contract
from aris.core.bus.behavior.tools import memory as memory_contract
from aris.core.bus.behavior.tools import platforms as platforms_contract
from aris.core.tools import ToolSpec

CONTRACTS = {
    "knowledge": knowledge_contract.ai_tools,
    "mcp": mcp_contract.ai_tools,
    "memory": memory_contract.ai_tools,
    "platforms": platforms_contract.ai_tools,
}
PATHS = {
    "knowledge": "behavior.tools.knowledge.ai_tools",
    "mcp": "behavior.tools.mcp.ai_tools",
    "memory": "behavior.tools.memory.ai_tools",
    "platforms": "behavior.tools.platforms.ai_tools",
}


def _spec(
    name: str = "echo",
    *,
    enabled: bool = True,
    owner: str = "fake_mod",
    **extra: Any,
) -> ToolSpec:
    """构造一条最小可用的声明（fn 原样回显参数）。"""

    def _fn(**kwargs: Any) -> Any:
        return kwargs

    return ToolSpec(
        name=name,
        description=f"{name}：测试用回显工具",
        parameters={"type": "object", "properties": {}},
        fn=_fn,
        owner=owner,
        enabled=enabled,
        **extra,
    )


def _providers(stack: ExitStack, providers: dict[str, Any]) -> None:
    for name, contract in CONTRACTS.items():
        fn = providers.get(name, list)
        stack.enter_context(contract.override(fn))


def test_collects_declared_specs() -> None:
    """声明收编：owner / needs_context / enabled 全部落表。"""
    with ExitStack() as stack:
        _providers(stack, {"knowledge": lambda: [_spec("echo", needs_context=True)]})
        registry = ToolRegistry()
        register_declared_tools(registry)

    names = [t.definition.name for t in registry.items()]
    assert "echo" in names
    echo = next(t for t in registry.items() if t.definition.name == "echo")
    assert echo.owner == "fake_mod"
    assert echo.needs_context is True
    assert registry.declaration_failures == []


def test_provider_failures_are_isolated() -> None:
    """一个提供方抛错 / 返回畸形类型不影响下一家。"""

    def _boom() -> list[ToolSpec]:
        raise RuntimeError("provider exploded")

    with ExitStack() as stack:
        _providers(
            stack,
            {
                "knowledge": _boom,
                "mcp": lambda: "不是列表",
                "memory": lambda: [_spec("good_tool")],
            },
        )
        registry = ToolRegistry()
        register_declared_tools(registry)

    failed = {provider for provider, _ in registry.declaration_failures}
    assert failed == {PATHS["knowledge"], PATHS["mcp"]}
    assert "good_tool" in [t.definition.name for t in registry.items()]


def test_empty_declaration_is_not_a_failure() -> None:
    """空列表 = 该模块没有工具，合法状态，不算探询失败。"""
    with ExitStack() as stack:
        _providers(stack, {})
        registry = ToolRegistry()
        register_declared_tools(registry)

    assert registry.items() == []
    assert registry.declaration_failures == []


def test_malformed_spec_recorded() -> None:
    """畸形声明只记失败，其余 spec 照常收编。"""

    def fake_provider() -> list[ToolSpec]:
        return [_spec("ok_tool"), _spec("")]

    with ExitStack() as stack:
        _providers(stack, {"knowledge": fake_provider})
        registry = ToolRegistry()
        register_declared_tools(registry)

    assert "ok_tool" in [t.definition.name for t in registry.items()]
    assert any("name" in error for _, error in registry.declaration_failures)


def test_disabled_spec_hidden_from_model() -> None:
    """enabled=False：照常登记（CLI 可枚举），definitions() 过滤掉。"""
    registry = ToolRegistry()
    registry.register_spec(_spec("hidden", enabled=False))
    registry.register_spec(_spec("shown"))

    assert [d.name for d in registry.definitions()] == ["shown"]
    assert [t.definition.name for t in registry.items()] == ["hidden", "shown"]


def test_duplicate_registration_wins_last() -> None:
    """重名注册：warning 后后注册者胜（owner 跟随后者）。"""
    registry = ToolRegistry()
    registry.register_spec(_spec("dup", owner="behavior"))
    registry.register_spec(_spec("dup", owner="fake_mod"))

    dup = next(t for t in registry.items() if t.definition.name == "dup")
    assert dup.owner == "fake_mod"
    assert len(registry.items()) == 1


def test_runtime_collects_declared_tools() -> None:
    """BehaviorRuntime 装配顺序：内置 → 声明探询，声明进运行注册表。"""
    from aris.behavior.runtime import BehaviorRuntime

    specs = [_spec("fake_echo")]

    with ExitStack() as stack:
        _providers(stack, {"knowledge": lambda: specs})
        runtime = BehaviorRuntime(_FakeEngine())
        names = {t.definition.name for t in runtime.registry.items()}
    assert "fake_echo" in names
    assert "activate_skill" in names


class _FakeEngine:
    """最省事的假引擎：BehaviorRuntime 只存引用，不真正调用。"""


def test_is_enabled_filters_per_context() -> None:
    """is_enabled：按本轮上下文决定可见性；无上下文时不显示。"""
    from aris.core.tools import ToolContext

    registry = ToolRegistry()
    registry.register_spec(
        _spec("conditional", is_enabled=lambda ctx: ctx is not None and ctx.cid == "c1")
    )
    registry.register_spec(_spec("always"))

    def names(context=None):
        return [d.name for d in registry.definitions(context)]

    assert names(ToolContext(cid="c1")) == ["conditional", "always"]
    assert names(ToolContext(cid="c2")) == ["always"]
    assert names() == ["always"]
