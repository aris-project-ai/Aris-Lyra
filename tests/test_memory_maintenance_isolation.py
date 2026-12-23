"""S10 T19：维护运行的作用域按 cid 隔离。

多角色各有自己的串行队列，不同 cid 的维护可以同时进行：
当前运行不能是单值，维护写工具也只能写自己 cid 的那一份。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from aris.core.tools import ToolContext
from aris.memory.maintain.run import MaintenanceRun, activate, current, require
from aris.memory.maintain.tools import memory_write_events, memory_write_fortnightly_journal


def test_maintenance_runs_are_per_cid_and_restore() -> None:
    backend = SimpleNamespace()
    c1_first = MaintenanceRun(cid="c1", backend=backend)
    c1_second = MaintenanceRun(cid="c1", backend=backend)
    c2 = MaintenanceRun(cid="c2", backend=backend)
    with activate(c1_first), activate(c2):
        assert current("c1") is c1_first
        assert current("c2") is c2
        # 同时有两个运行时，不带 cid 的查询不猜
        assert current() is None
        with pytest.raises(RuntimeError):
            require()
        with activate(c1_second):
            assert current("c1") is c1_second
            assert current("c2") is c2
        assert current("c1") is c1_first
        assert current("c2") is c2
    assert current("c1") is None
    assert current("c2") is None
    with pytest.raises(RuntimeError):
        require("c1")


def test_maintenance_tools_write_to_own_cid() -> None:
    backend = SimpleNamespace()
    run1 = MaintenanceRun(cid="c1", backend=backend)
    run2 = MaintenanceRun(cid="c2", backend=backend)
    with activate(run1), activate(run2):
        memory_write_events([{"content": "c1 的事"}], _context=ToolContext(cid="c1"))
        memory_write_events(
            [{"content": "c2 的事"}, {"content": "c2 的第二件"}],
            _context=ToolContext(cid="c2"),
        )
        memory_write_fortnightly_journal("c2 的两周记", _context=ToolContext(cid="c2"))
    assert [e["content"] for e in run1.buffer] == ["c1 的事"]
    assert [e["content"] for e in run2.buffer] == ["c2 的事", "c2 的第二件"]
    assert run1.journal_text is None
    assert run2.journal_text == "c2 的两周记"
