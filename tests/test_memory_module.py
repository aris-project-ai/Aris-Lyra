"""S10 T1：memory 模块装配、配置登记与嵌套配置读写。

覆盖：
- `memory` 已进 `MODULES` 与 `ModulesConfig`（漏字段 = 静默关不掉，S9 踩过）；
- 种子 `modules.toml` / `memory.toml` / `compact.toml` 都存在；
- `memory.toml` 的 39 个键全部进 `config.items`，且全部标 `advanced`；
- 嵌套表能真正读进 dataclass（`[weight]` 不是裸 dict）；
- 没有库是正常状态（`uninitialized` 不是错误）。
"""

from __future__ import annotations

import dataclasses
import tomllib

import pytest

from aris.infra import paths
from aris.infra.modules import MODULES, ModulesConfig, resolve_modules


def test_memory_module_spec_exists() -> None:
    """memory 必须有一个 ModuleSpec，且声明依赖 store。"""
    specs = {spec.name: spec for spec in MODULES}
    assert "memory" in specs
    spec = specs["memory"]
    assert spec.import_path == "aris.memory"
    assert "store" in spec.depends_on
    assert "memory." in spec.services
    assert "memory" in spec.steps


def test_memory_switch_field_matches_spec() -> None:
    """ModulesConfig 必须有 memory 字段（否则 modules.toml 写了也关不掉）。"""
    fields = {f.name for f in dataclasses.fields(ModulesConfig)}
    specs = {spec.name for spec in MODULES}
    assert specs - fields == set(), f"缺开关字段：{sorted(specs - fields)}"
    assert fields - specs == set(), f"多余的字段：{sorted(fields - specs)}"


def test_disable_store_cascades_to_memory() -> None:
    """关掉 store 时 memory 级联关闭（memory 整体依赖 store）。"""
    state = resolve_modules(ModulesConfig(), overrides={"store": False})
    assert state.enabled["memory"] is False
    assert "memory" in state.enabled_steps()


def test_disable_memory_does_not_affect_others() -> None:
    """关掉 memory 只影响自己。"""
    state = resolve_modules(ModulesConfig(), overrides={"memory": False})
    assert state.enabled["memory"] is False
    assert state.enabled["character"] is True
    assert state.enabled["knowledge"] is True


@pytest.mark.parametrize("name", ["modules.toml", "memory.toml", "compact.toml"])
def test_seed_templates_exist(name: str) -> None:
    """种子模板必须存在，否则首次启动的用户看不到可选项。"""
    seed = paths.seed_config_file(name)
    assert seed is not None, f"种子模板 {name} 不存在"
    assert tomllib.loads(seed.read_text(encoding="utf-8")) is not None


def test_seed_modules_toml_has_memory_switch() -> None:
    seed = paths.seed_config_file("modules.toml")
    assert seed is not None
    table = tomllib.loads(seed.read_text(encoding="utf-8")).get("modules", {})
    assert "memory" in table


def test_all_memory_keys_are_advanced() -> None:
    """记忆数值键默认在设置页隐藏，由「高级记忆参数」统一放出。"""
    from aris.config_registry import load_all

    items = [i for i in load_all() if i.file == "memory.toml"]
    assert items, "memory.toml 没有任何配置项被登记"
    not_advanced = [i.key for i in items if not i.advanced]
    assert not_advanced == [], f"这些记忆键没标 advanced：{not_advanced}"


def test_memory_keys_expand_nested_tables() -> None:
    """嵌套 dataclass 必须展开成 `weight.important_threshold` 这种键。"""
    from aris.config_registry import load_all

    keys = {i.key for i in load_all() if i.file == "memory.toml"}
    assert "memory.weight.important_threshold" in keys
    assert "memory.inject.key_max" in keys
    assert "memory.retrieval.rrf_k" in keys
    assert "memory.fortnightly.enabled" in keys
    assert "memory.weight" not in keys, "嵌套表被当成了单个对象"


def test_memory_section_paths() -> None:
    """section 路径要能定位到 TOML 表。"""
    from aris.config_registry import load_all

    by_key = {i.key: i for i in load_all() if i.file == "memory.toml"}
    assert by_key["memory.weight.important_threshold"].section == "weight"
    assert by_key["memory.notes.max_count"].section == "notes"


def test_nested_table_loads_into_dataclass(tmp_path, monkeypatch) -> None:
    """`[weight]` 要真的写进 WeightConfig，不是把 dict 赋给字段。"""
    from aris.infra import toml as toml_mod
    from aris.memory.conf import MemoryConfig

    body = "[weight]\nimportant_threshold = 0.5\n[notes]\nmax_count = 42\n"
    path = tmp_path / "memory.toml"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(
        toml_mod, "config_path", lambda name: path if name == "memory.toml" else None
    )

    cfg = toml_mod.load_config(MemoryConfig(), "memory.toml")
    assert cfg.weight.important_threshold == 0.5
    assert cfg.notes.max_count == 42
    # 没写的保持代码默认
    assert cfg.weight.promote_window_days == 30
    assert cfg.inject.key_max == 7
    # 关键：类型是 dataclass，不是 dict
    assert type(cfg.weight).__name__ == "WeightConfig"


def test_uninitialized_is_not_an_error(monkeypatch) -> None:
    """没有记忆库 = 正常状态：status 报告 0 个库，start 不抛异常。"""
    from aris.memory.library import discovery, layout
    from aris.memory.service import MemoryService

    # 开发机上可能有真库：把「有没有库」的两条来源都隔离掉
    monkeypatch.setattr(layout, "list_sqlite_files", lambda: [])
    monkeypatch.setattr(discovery, "list_full_libraries", lambda conn: [])
    service = MemoryService()
    info = service.status()
    assert info["enabled"] is True
    assert info["libraries"] == 0
    # 不抛异常就是通过——没有库不是错误
    assert isinstance(service.start(), str)
