"""S1 T3：工具开关（tools.toml [disabled].tools）。"""

from __future__ import annotations

from aris.behavior.conf import ToolsConfig, load_tools_config
from aris.behavior.registry import ToolRegistry
from aris.core.tools import ToolResult


def _registry(disabled: set[str] | None = None) -> ToolRegistry:
    return ToolRegistry(disabled=disabled)


def test_disabled_tool_not_in_definitions() -> None:
    registry = _registry({"echo"})
    registry.register("echo", description="e", parameters={}, fn=lambda **kw: "x")
    registry.register("keep", description="k", parameters={}, fn=lambda **kw: "y")
    assert [d.name for d in registry.definitions()] == ["keep"]


def test_disabled_tool_execute_rejected() -> None:
    registry = _registry({"echo"})
    registry.register("echo", description="e", parameters={}, fn=lambda **kw: "x")
    result = registry.execute("echo", {}).content
    assert "已关闭" in result or "closed" in result


def test_enabled_tool_still_runs() -> None:
    registry = _registry({"echo"})
    registry.register("keep", description="k", parameters={}, fn=lambda **kw: "y")
    assert registry.execute("keep", {}).content == "y"


def test_tool_returning_tool_result_is_not_json_serialized() -> None:
    """工具 fn 可直接返回统一 ToolResult；不得被 json.dumps 判成参数不匹配。"""
    registry = _registry()
    registry.register(
        "send",
        description="s",
        parameters={},
        fn=lambda **kw: ToolResult(ok=False, content="[发送失败]", error_code="tool_error"),
    )
    result = registry.execute("send", {})
    assert result.ok is False
    assert result.content == "[发送失败]"
    assert result.error_code == "tool_error"


def test_disabled_snapshot_and_names() -> None:
    registry = _registry({"echo"})
    registry.register("echo", description="e", parameters={}, fn=lambda **kw: "x")
    assert registry.disabled == {"echo"}
    assert "echo" in registry.names()


def test_load_tools_config_reads_disabled_table(tmp_path, monkeypatch) -> None:
    cfg = tmp_path / "tools.toml"
    cfg.write_text('[disabled]\ntools = ["web_search", "get_current_time"]\n', encoding="utf-8")
    monkeypatch.setattr("aris.infra.toml.config_path", lambda name: cfg)
    loaded = load_tools_config()
    assert loaded.disabled == ["web_search", "get_current_time"]


def test_load_tools_config_missing_file_is_all_on(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("aris.infra.toml.config_path", lambda name: None)
    assert load_tools_config() == ToolsConfig()
