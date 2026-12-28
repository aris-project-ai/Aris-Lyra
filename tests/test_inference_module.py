"""S5b T1：inference 模块骨架（可开关 · 无副作用 · 只读事实）。

守的是 AGENTS §6 的两条：

- 模块关掉后 `aris services list` 里没有已绑定的 `inference.` 契约（绑定收在 `register()`）；
- `inference.status` 只读：不下载、不安装、不加载、不写盘。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aris.core.bus import services
from aris.core.bus.inference import status as bus_inference_status
from aris.infra.modules import MODULES, ModulesConfig, resolve_modules


def test_module_registered_in_registry() -> None:
    """inference 出现在模块清单里，且服务前缀 / 启动步骤都声明了。"""
    spec = next((s for s in MODULES if s.name == "inference"), None)
    assert spec is not None, "inference 未登记到 infra/modules.py 的 MODULES"
    assert spec.import_path == "aris.inference"
    assert spec.steps == ("inference",)


def test_module_enabled_by_default() -> None:
    state = resolve_modules(ModulesConfig())
    assert state.enabled["inference"] is True


def test_disabling_inference_only_affects_itself() -> None:
    """inference 是叶子模块：关掉它不该级联关掉别人。"""
    state = resolve_modules(ModulesConfig(), overrides={"inference": False})
    assert state.enabled["inference"] is False
    assert [name for name, ok in state.enabled.items() if not ok] == ["inference"]
    assert state.enabled_steps()["inference"].startswith("模块 inference 已关闭")


def test_register_provides_status() -> None:
    """register() 幂等，且注册出与 ModuleSpec 前缀一致的服务名。"""
    from aris.inference import register

    register()
    register()  # 重注册不应抛（same-target 幂等）
    assert bus_inference_status.bound
    assert any(info.path.startswith("inference.") and info.bound for info in services())


def test_status_is_read_only_facts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """status() 只读：不创建目录、不下载，字段齐全。"""
    from aris.inference.service import status

    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))
    info = status()

    assert set(info) == {"runtime", "models", "cpu", "config", "runtimes", "runtime_root"}
    assert info["runtime"]["path"].endswith("runtime")
    assert info["models"]["path"].endswith("models")
    assert info["cpu"]["cores"] >= 1
    assert 1 <= info["cpu"]["threads"] <= 8
    assert info["config"]["download_source"]
    # 只读：两个目录都不该被 status() 创建出来
    assert not (tmp_path / "runtime").exists()
    assert not (tmp_path / "models").exists()


def test_status_json_safe() -> None:
    """总线服务返回值必须能直接 JSON 序列化（WebUI / CLI --json 共用）。"""
    from aris.inference.service import status

    json.dumps(status(), ensure_ascii=False)


def test_import_has_no_side_effects() -> None:
    """模块 import 不注册服务：`provide()` 只出现在 register() 路径上。"""
    source = Path(__file__).resolve().parents[1] / "src" / "aris" / "inference" / "__init__.py"
    text = source.read_text(encoding="utf-8")
    # `provide(` 只允许出现在 register() 的函数体内（缩进行），模块顶层不得调用
    top_level = [line for line in text.splitlines() if line.startswith("provide(")]
    assert top_level == [], f"inference/__init__.py 顶层不得 provide(): {top_level}"
