"""serve 服务探针：只按 assemble() 注入的实际装配集核验依赖。"""

from __future__ import annotations

import pytest

from aris.core.bus import set_assembled
from aris.infra import modules
from aris.serve import assemble, steps


def test_probe_services_uses_assembled_set_not_config(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        set_assembled(frozenset())
        monkeypatch.setattr(modules, "module_enabled", lambda name: True)
        result = steps._probe_services()
        assert "0 个依赖服务" in result
    finally:
        monkeypatch.undo()
        assemble()


def test_probe_services_checks_assembled_modules() -> None:
    assemble()
    assert "全部就绪" in steps._probe_services()
