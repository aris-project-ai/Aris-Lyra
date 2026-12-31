"""S1 T8：serve 三档四态、常驻收尾、WebUI 端口 fallback。"""

from __future__ import annotations

import socket

from aris.serve import run_plan, serve  # noqa: F401
from aris.serve.steps import ServeStep
from aris.webui import _free_port


def _step(
    name: str, *, level: str = "optional", start=None, stop=None, resident=False
) -> ServeStep:
    return ServeStep(
        name=name,
        label=name,
        probe=lambda: f"{name} ok",
        level=level,
        start=start,
        stop=stop,
        resident=resident,
    )


def test_free_port_skips_busy_port() -> None:
    """配置端口被占时向上顺延。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        busy = int(sock.getsockname()[1])
        assert _free_port("127.0.0.1", busy) != busy


def test_teardown_calls_stop_in_reverse() -> None:
    """收尾按装配顺序倒序调用 stop。"""
    from aris.serve import _teardown_steps
    from aris.serve.conf import ServeConfig

    calls: list[str] = []
    steps = [
        _step("a", stop=lambda: calls.append("a")),
        _step("b", stop=lambda: calls.append("b")),
    ]
    _teardown_steps(steps, ServeConfig(stop_db_on_exit=False))
    assert calls == ["b", "a"]


def test_teardown_stop_failure_is_warning_only() -> None:
    """单个 stop 失败不连坐。"""
    from aris.serve import _teardown_steps
    from aris.serve.conf import ServeConfig

    calls: list[str] = []

    def boom() -> None:
        raise RuntimeError("停不下来")

    steps = [
        _step("a", stop=boom),
        _step("b", stop=lambda: calls.append("b")),
    ]
    _teardown_steps(steps, ServeConfig(stop_db_on_exit=False))
    assert calls == ["b"]


def test_steps_are_four_state_capable() -> None:
    """Outcome 支持 degraded（四态之一）。"""
    from aris.serve import StepOutcome

    outcome = StepOutcome(_step("x"), "degraded", "残缺运行")
    assert "!" in outcome.line
