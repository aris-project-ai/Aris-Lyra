"""S1 T1：可关模块 import 不产生注册副作用（方案 D）。

`store` / `knowledge` / `mcp` / `webui` / `character` / `behavior` 的
`__init__.py` 只做定义 / re-export：`provide()` 与迁移登记都收进模块级
`register()`，由组装根按模块开关显式调用。
"""

from __future__ import annotations

import importlib
import subprocess
import sys

import pytest

SERVICES = {
    "store": ("store.health", "store.connect", "store.embed"),
    "knowledge": ("knowledge.ingest", "knowledge.search", "knowledge.ai_tools"),
    "mcp": ("mcp.ai_tools", "mcp.call_tool", "mcp.status"),
    "webui": ("webui.probe", "webui.start"),
    "character": ("character.system_prompt", "character.resolve"),
    "behavior": ("skills.list", "skills.detail"),
}


@pytest.mark.parametrize("module, service_names", sorted(SERVICES.items()))
def test_import_has_no_side_effects(module: str, service_names: tuple[str, ...]) -> None:
    """在干净子进程里只 import 该模块：服务不应被注册。"""
    names = ", ".join(repr(name) for name in service_names)
    code = (
        "import sys\n"
        f"import aris.{module}\n"
        "from aris.core import services\n"
        f"names = ({names})\n"
        "registered = [n for n in names if n in services()]\n"
        "assert not registered, registered\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_knowledge_register_registers_services() -> None:
    """显式 register() 后服务就位（与 import 副作用分开）。"""
    from aris.core import bus

    module = importlib.import_module("aris.knowledge")
    module.register()
    for name in ("knowledge.ingest", "knowledge.search", "knowledge.ai_tools"):
        assert bus.has_service(name), name


def test_register_is_idempotent_for_character() -> None:
    from aris.core import bus

    module = importlib.import_module("aris.character")
    module.register()
    module.register()
    assert bus.has_service("character.resolve")
