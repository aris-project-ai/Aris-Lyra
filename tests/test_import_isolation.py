"""可关模块 import 不产生绑定副作用；显式 register() 才绑定契约服务。"""

from __future__ import annotations

import importlib
import subprocess
import sys

import pytest

from aris.core.bus.character import resolve as bus_character_resolve

SERVICES = {
    "store": ("store.health", "store.connect", "store.embed.run"),
    "knowledge": ("knowledge.ingest", "knowledge.search", "behavior.tools.knowledge.ai_tools"),
    "mcp": (
        "behavior.tools.mcp.ai_tools",
        "behavior.mcp.call_tool",
        "behavior.mcp.status",
    ),
    "webui": ("webui.probe", "webui.start"),
    "character": ("character.system_prompt", "character.resolve"),
    "behavior": ("behavior.skills.list", "behavior.skills.detail"),
}


@pytest.mark.parametrize("module, service_names", sorted(SERVICES.items()))
def test_import_has_no_side_effects(module: str, service_names: tuple[str, ...]) -> None:
    """在干净子进程里只 import 该模块：契约不应被绑定。"""
    names = ", ".join(repr(name) for name in service_names)
    code = (
        "import sys\n"
        f"import aris.{module}\n"
        "from aris.core.bus import services\n"
        f"names = ({names})\n"
        "bound = [info.path for info in services() if info.path in names and info.bound]\n"
        "assert not bound, bound\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_knowledge_register_registers_services() -> None:
    """显式 register() 后契约绑定就位（与 import 副作用分开）。"""
    from aris.core.bus.behavior.tools.knowledge import ai_tools as knowledge_ai_tools
    from aris.core.bus.knowledge import ingest, search

    module = importlib.import_module("aris.knowledge")
    module.register()
    assert ingest.bound
    assert search.bound
    assert knowledge_ai_tools.bound


def test_register_is_idempotent_for_character() -> None:
    module = importlib.import_module("aris.character")
    module.register()
    module.register()
    assert bus_character_resolve.bound
