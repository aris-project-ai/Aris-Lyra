"""配置项元数据：设置页 / CLI / 文档共用一套事实（S1 T1）。

设计要点（见 `docs/process/v1.0.0-plan.md` §3.3 与 `docs/process/v1/S1-foundation.md` T1）：

- 元数据**贴在 dataclass 字段上**（`Annotated`），默认值就是字段默认值，不另抄一份；
- `config_file(filename, scope=...)` 在配置类定义处登记「类 ↔ toml 文件」；
- `iter_items()` 从注解与字段推导键名 / 类型 / 默认值 / 选项，`Item` 只写额外语义；
- 本模块只留机制，`infra` 不 import 业务模块；固定清单在 `aris/config_registry.py`。
"""

from __future__ import annotations

import dataclasses
import types
import typing
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, TypeVar, get_args, get_origin

# 文件主名 → 分类 tab（顺序即展示顺序）；没登记的回落文件主名
CATEGORY_MAP: dict[str, str] = {
    "chat": "chat",
    "compact": "memory",  # 上下文压缩与记忆同属「整理历史」，放记忆 tab 的「高级记忆参数」下
    "search": "models",
    "decision": "decision",
    "memory": "memory",
    "knowledge": "knowledge",
    "store": "storage",
    "inference": "inference",
    "serve": "network",
    "webui": "network",
    "logging": "logs",
    "audit": "logs",
    "notify": "logs",
}

# 字段级分类覆盖：settings.toml 是「启动参数」，按字段归 tab
_FIELD_CATEGORY: dict[tuple[str, str], str] = {
    ("settings", "llm_providers_file"): "models",
    ("settings", "llm_fallback_timeout"): "models",
    ("settings", "llm_first_token_stall"): "models",
    ("settings", "llm_error_mode"): "models",
    ("settings", "llm_error_text"): "models",
    ("settings", "log_level"): "logs",
    ("settings", "language"): "ui",
}

# 模块归属：默认取文件主名，少数文件归到别的模块
_MODULE_OF_FILE: dict[str, str] = {
    "chat": "behavior",
    "compact": "behavior",  # 压缩作用于会话历史，归 chat（behavior 模块）
    "search": "behavior",
    "settings": "core",
    "logging": "core",
    "audit": "core",
    "notify": "core",
    "serve": "core",
    "store": "store",
    "knowledge": "knowledge",
    "inference": "inference",
    "mcp": "behavior",
    "webui": "webui",
}

ControlKind = str  # text / textarea / number / switch / select / path / color


@dataclass(frozen=True)
class Item:
    """一个配置项的额外语义（能自动推导的都不填）。"""

    section: str | None = None
    control: ControlKind | None = None
    apply: str = "restart"  # restart / hot
    required: bool = False
    auto_empty: bool = False
    secret: bool = False
    hidden: bool = False
    advanced: bool = False
    experimental: bool = False
    min: float | None = None
    max: float | None = None
    step: float | None = None
    pattern: str | None = None
    condition: dict[str, Any] | None = None
    section_condition: dict[str, Any] | None = None
    collapsed: bool = False
    options: tuple[str, ...] | None = None
    category: str | None = None


@dataclass(frozen=True)
class ConfigFile:
    """一个已登记的配置文件。"""

    filename: str
    scope: str  # profile / global
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConfigItem:
    """`config.items` 的一项（扁平结构，前端按 category→section 自己分组）。"""

    key: str
    file: str
    scope: str
    module: str
    category: str
    section: str | None
    type: str
    default: Any
    control: str
    apply: str
    required: bool
    auto_empty: bool
    secret: bool
    hidden: bool
    advanced: bool
    experimental: bool
    nullable: bool
    choices: list[str] | None
    min: float | None
    max: float | None
    step: float | None
    pattern: str | None
    options: tuple[str, ...] | None
    collapsed: bool
    condition: dict[str, Any] | None
    section_condition: dict[str, Any] | None

    def as_dict(self) -> dict[str, Any]:
        """给总线服务 / 前端用的 JSON 安全结构（Path / Enum 转值）。"""
        return {
            "key": self.key,
            "file": self.file,
            "scope": self.scope,
            "module": self.module,
            "category": self.category,
            "section": self.section,
            "type": self.type,
            "default": _json_safe(self.default),
            "control": self.control,
            "apply": self.apply,
            "required": self.required,
            "auto_empty": self.auto_empty,
            "secret": self.secret,
            "hidden": self.hidden,
            "advanced": self.advanced,
            "experimental": self.experimental,
            "nullable": self.nullable,
            "choices": self.choices,
            "min": self.min,
            "max": self.max,
            "step": self.step,
            "pattern": self.pattern,
            "options": list(self.options) if self.options else None,
            "collapsed": self.collapsed,
            "condition": self.condition,
            "section_condition": self.section_condition,
        }


# (配置类, 登记信息) 列表；按登记顺序出项
_registry: list[tuple[type, ConfigFile]] = []

_ConfigCls = TypeVar("_ConfigCls", bound=type[Any])


def config_file(
    filename: str,
    *,
    scope: str = "profile",
    exclude: Iterable[str] = (),
) -> Callable[[_ConfigCls], _ConfigCls]:
    """登记「配置类 ↔ toml 文件」；类定义处装饰。

    `scope` 按文件定（profile = 随配置档，global = 全局）；`exclude` 排除
    结构化字段（表 / 数组），它们走专用页面、不进通用设置页。
    """
    if scope not in {"profile", "global"}:
        raise ValueError(f"未知 scope {scope!r}（只允许 profile / global）")

    def decorator(cls: _ConfigCls) -> _ConfigCls:
        _registry[:] = [entry for entry in _registry if entry[0] is not cls]
        _registry.append((cls, ConfigFile(filename=filename, scope=scope, exclude=tuple(exclude))))
        return cls

    return decorator


def _file_stem(filename: str) -> str:
    return filename[:-5] if filename.endswith(".toml") else filename


def _unwrap_annotated(annotation: Any) -> tuple[Any, Item | None]:
    """剥掉 `Annotated`，返回 (真实类型, Item)。"""
    if get_origin(annotation) is Annotated:
        base, *extras = get_args(annotation)
        item = next((e for e in extras if isinstance(e, Item)), None)
        return base, item
    return annotation, None


def _is_optional(annotation: Any) -> bool:
    """`X | None` / `Optional[X]` 判定。"""
    origin = get_origin(annotation)
    if origin is typing.Union or origin is types.UnionType:
        return type(None) in get_args(annotation)
    return False


def _strip_optional(annotation: Any) -> Any:
    origin = get_origin(annotation)
    if origin is typing.Union or origin is types.UnionType:
        args = [a for a in get_args(annotation) if a is not type(None)]
        return args[0] if len(args) == 1 else annotation
    return annotation


def _type_name(annotation: Any) -> str:
    annotation = _strip_optional(annotation)
    if annotation is bool:
        return "bool"
    if annotation is int:
        return "int"
    if annotation is float:
        return "float"
    if annotation is str:
        return "str"
    if annotation is Path:
        return "path"
    if get_origin(annotation) is typing.Literal:
        return "str"
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return "str"
    return "str"


def _choices(annotation: Any) -> list[str] | None:
    annotation = _strip_optional(annotation)
    if get_origin(annotation) is typing.Literal:
        return [str(arg) for arg in get_args(annotation)]
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return [str(member.value) for member in annotation]
    return None


def _control(annotation: Any, item: Item, default: Any) -> str:
    if item.control:
        return item.control
    type_name = _type_name(annotation)
    if type_name == "bool":
        return "switch"
    if type_name in {"int", "float"}:
        return "number"
    if type_name == "path":
        return "path"
    if _choices(annotation):
        return "select"
    if isinstance(default, str) and "\n" in default:
        return "textarea"
    return "text"


def _json_safe(value: Any) -> Any:
    """Path / Enum / tuple / pydantic 缺省转 JSON 安全值。"""
    if value is None:
        return None
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    # pydantic 的「无默认值」哨兵不是 JSON，类型也不在白名单里
    if type(value).__name__ == "PydanticUndefinedType":
        return None
    if isinstance(value, tuple):
        return [_json_safe(v) for v in value]
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    return value


@dataclass(frozen=True)
class _FieldInfo:
    """dataclass / pydantic 字段的统一视图。"""

    name: str
    type: Any
    default: Any


def _fields_of(cls: type) -> Iterator[_FieldInfo]:
    """取配置类字段：dataclass 用 fields()，pydantic 用 model_fields。"""
    if dataclasses.is_dataclass(cls):
        # 模块普遍 `from __future__ import annotations`，field.type 是字符串；
        # 这里统一用 get_type_hints 解析成真实类型（保留 Annotated）
        hints = _type_hints(cls)
        for field_info in dataclasses.fields(cls):
            yield _FieldInfo(
                field_info.name,
                hints.get(field_info.name, field_info.type),
                _default_of(field_info),
            )
        return
    model_fields = getattr(cls, "model_fields", None)
    if not isinstance(model_fields, dict):
        raise TypeError(f"{cls!r} 既不是 dataclass 也不是 pydantic 模型")
    for name, info in model_fields.items():
        yield _FieldInfo(name, info.annotation, _default_of(info))


def _type_hints(cls: type) -> dict[str, Any]:
    """解析注解（保留 Annotated）；解析失败时退回原始字符串注解。"""
    import sys

    module = sys.modules.get(cls.__module__)
    globalns = vars(module) if module is not None else None
    try:
        return typing.get_type_hints(cls, globalns=globalns, include_extras=True)
    except NameError, TypeError:
        return {}


def _default_of(field_info: Any) -> Any:
    """取字段默认值（pydantic 的默认值不能受环境变量影响，只取类字段默认）。"""
    default = getattr(field_info, "default", dataclasses.MISSING)
    # pydantic 的「无默认值」用 PydanticUndefined 表示，等价于 MISSING
    if type(default).__name__ == "PydanticUndefinedType":
        default = dataclasses.MISSING
    if default is not dataclasses.MISSING:
        return default
    factory = getattr(field_info, "default_factory", None)
    if factory is not None and factory is not dataclasses.MISSING:
        try:
            return factory()
        except Exception:  # noqa: BLE001 —— 默认工厂失败不应该让元数据整体崩
            return None
    return None


def _items_for(cls: type, entry: ConfigFile) -> Iterator[ConfigItem]:
    stem = _file_stem(entry.filename)
    module = _MODULE_OF_FILE.get(stem, stem)
    fallback_category = CATEGORY_MAP.get(stem, stem)
    yield from _items_of(cls, entry, stem, module, fallback_category, "", None)


def _items_of(
    cls: type,
    entry: ConfigFile,
    stem: str,
    module: str,
    fallback_category: str,
    prefix: str,
    parent_section: str | None,
) -> Iterator[ConfigItem]:
    """递归产出一个配置类的全部项（**嵌套 dataclass 展开成 `a.b`**）。

    嵌套不是为了炫技：契约里记忆参数本来就分节（`[weight]` / `[inject]` / `[retrieval]`…），
    不展开的话设置页只会看到一个 `memory.weight` 对象，改都改不了。
    """
    for field_info in _fields_of(cls):
        name = field_info.name
        if name in entry.exclude or name == "data_dir":
            continue
        annotation, item = _unwrap_annotated(field_info.type)
        item = item or Item()
        # 嵌套 dataclass：展开成子项，section 路径 = 父 section + 本字段名
        if (
            isinstance(annotation, type)
            and is_dataclass(annotation)
            and not isinstance(field_info.default, dict)
        ):
            child_section = f"{parent_section}.{name}" if parent_section else name
            yield from _items_of(
                annotation,
                entry,
                stem,
                module,
                fallback_category,
                f"{prefix}{name}.",
                child_section,
            )
            continue
        default = field_info.default
        key = f"{stem}.{prefix}{name}"
        category = item.category or _FIELD_CATEGORY.get((stem, name), fallback_category)
        yield ConfigItem(
            key=key,
            file=entry.filename,
            scope=entry.scope,
            module=module,
            category=category,
            section=item.section or parent_section,
            type=_type_name(annotation),
            default=default,
            control=_control(annotation, item, default),
            apply=item.apply,
            required=item.required,
            auto_empty=item.auto_empty,
            secret=item.secret,
            hidden=item.hidden,
            advanced=item.advanced,
            experimental=item.experimental,
            nullable=_is_optional(annotation),
            choices=_choices(annotation),
            min=item.min,
            max=item.max,
            step=item.step,
            pattern=item.pattern,
            options=item.options,
            collapsed=item.collapsed,
            condition=item.condition,
            section_condition=item.section_condition,
        )


def iter_items() -> Iterator[ConfigItem]:
    """按登记顺序遍历全部配置项（不依赖模块开关，也不连库）。"""
    for cls, entry in _registry:
        yield from _items_for(cls, entry)


def registered_files() -> list[ConfigFile]:
    """已登记的配置文件（测试 / 防漂移用）。"""
    return [entry for _, entry in _registry]


def clear_registry() -> None:
    """清空登记表（测试用；生产路径不需要）。"""
    _registry.clear()


__all__ = [
    "CATEGORY_MAP",
    "ConfigFile",
    "ConfigItem",
    "Item",
    "clear_registry",
    "config_file",
    "iter_items",
    "registered_files",
]
