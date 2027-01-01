"""S1 T1：配置项元数据（覆盖 / 唯一 / 默认值 / 防漂移）。

守的是四件事：
- 每个登记文件都存在种子模板；
- 键名全局唯一、每个字段恰好一条；
- `Annotated` 解析正确（X | None → nullable，Literal / StrEnum → choices）；
- 模块开关全关时 `config.items` 仍返回全部条目；
- zh-CN 的 label / desc 全填。
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

import pytest

from aris import config_registry
from aris.infra import config_items as ci
from aris.infra.config_items import Item, config_file, iter_items
from aris.infra.paths import SEED_CONFIG_DIR
from aris.service.core.config import items as bus_core_config_items

SRC = Path(__file__).resolve().parents[1] / "src" / "aris"


@dataclass
class _Probe:
    """注解推导用探针（模块级：get_type_hints 需要模块命名空间）。"""

    maybe: Annotated[float | None, Item(section="x")] = None
    mode: Literal["a", "b"] = "a"
    flag: bool = False
    path_like: str = ""


@pytest.fixture(autouse=True)
def _fresh_registry():
    """每个用例从干净登记表开始，结束后恢复生产登记表。"""
    ci.clear_registry()
    yield
    ci.clear_registry()
    config_registry.load_all()


def test_every_registered_file_has_seed_template() -> None:
    for entry in config_registry.load_all() and iter_items():
        assert (SEED_CONFIG_DIR / entry.file).is_file(), entry.file


def test_keys_are_unique() -> None:
    items = list(iter_items())
    keys = [item.key for item in items]
    assert len(keys) == len(set(keys))


def test_every_item_has_required_metadata() -> None:
    for item in iter_items():
        assert item.type
        assert item.control
        assert item.apply in {"restart", "hot"}, item.key
        data = item.as_dict()
        json.dumps(data)  # 必须 JSON 可序列化


def _expected_paths(cls: type, exclude: tuple[str, ...]) -> list[str]:
    """字段的期望键路径：嵌套 dataclass 递归展开成 `a.b`（与 _items_of 同口径）。"""
    import dataclasses
    import typing

    hints = typing.get_type_hints(cls)
    paths: list[str] = []
    for field in dataclasses.fields(cls):
        if field.name in exclude or field.name == "data_dir":
            continue
        annotation = hints.get(field.name, field.type)
        if typing.get_origin(annotation) is typing.Annotated:
            annotation = typing.get_args(annotation)[0]
        if dataclasses.is_dataclass(annotation):
            paths.extend(f"{field.name}.{sub}" for sub in _expected_paths(annotation, exclude))
        else:
            paths.append(field.name)
    return paths


def test_one_item_per_field() -> None:
    """条目与 dataclass 字段一一对应：多写少写都算漂移。

    嵌套表（`[weight]` 这类）会展开成 `weight.important_threshold`，
    所以比对用的是点的路径而不是顶层字段名。
    """
    import dataclasses

    config_registry.load_all()
    class_count = 0
    for cls, entry in ci._registry:
        if not dataclasses.is_dataclass(cls):
            continue  # pydantic 模型的字段由 _fields_of 统一处理，这里只查 dataclass
        expected = _expected_paths(cls, entry.exclude)
        actual = [item.key.split(".", 1)[1] for item in ci._items_for(cls, entry)]
        assert sorted(actual) == sorted(expected), f"{cls.__name__}: {actual} vs {expected}"
        class_count += 1
    assert class_count > 0


def test_annotated_types() -> None:
    config_file("probe.toml")(_Probe)
    items = {item.key.split(".", 1)[1]: item for item in iter_items()}
    assert items["maybe"].nullable is True
    assert items["maybe"].type == "float"
    assert items["mode"].choices == ["a", "b"]
    assert items["mode"].control == "select"
    assert items["flag"].control == "switch"


def test_load_all_survives_all_modules_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """模块开关全关时仍能列出全部条目（load_all 不看开关）。"""
    monkeypatch.setattr(
        "aris.infra.modules.module_enabled",
        lambda name: False,
        raising=False,
    )
    ci.clear_registry()
    items = config_registry.load_all()
    assert items
    assert iter_items()


def test_config_items_service_marks_module_state() -> None:
    config_registry.load_all()
    items = bus_core_config_items()
    assert items
    for item in items:
        assert "module_enabled" in item
        assert item["module"] in {
            "core",
            "decision",
            "autorun",
            "behavior",
            "store",
            "knowledge",
            "memory",
            "mcp",
            "webui",
            "inference",
            "network",
        }


def test_zh_cn_labels_and_descs_complete() -> None:
    """每条 item 都有 zh-CN 的 label / desc（缺了测试红）。

    必须先 `load_all()`：`iter_items()` 只遍历**已 import 模块**的登记项，
    不触发登记会让测试看到不完整集合而漏守（S8 前曾漏 24 项）。
    """
    from aris.config_registry import load_all

    load_all()
    locale = SRC / "locales" / "zh-CN" / "config.json"
    data = json.loads(locale.read_text(encoding="utf-8"))
    missing = [
        key
        for item in iter_items()
        for key in (f"config.{item.key}.label", f"config.{item.key}.desc")
        if key not in data
    ]
    assert not missing, missing


def test_registered_files_only_exist_in_seed() -> None:
    """登记文件必须都在种子模板目录里，不出现「文档里有、磁盘上没有」。"""
    names = {entry.file for entry in ci.registered_files()}
    available = {path.name for path in SEED_CONFIG_DIR.glob("*.toml")}
    assert names <= available, names - available
