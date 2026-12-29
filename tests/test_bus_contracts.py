"""契约守门：运行期依赖边界、签名类型底线与旧字符串 API 零引用。"""

from __future__ import annotations

import ast
import pathlib
import sys

from aris.core.bus import services

ROOT = pathlib.Path(__file__).resolve().parents[1] / "src" / "aris"
BUS = ROOT / "service"
OLD_API = {"call", "provide", "has_service", "emit", "subscribe"}
FORBIDDEN_ANNOTATIONS = {"Any", "list", "dict"}
EXEMPT = {"_kernel.py", "types.py"}


def _contract_modules() -> list[pathlib.Path]:
    return [p for p in sorted(BUS.rglob("*.py")) if p.name not in EXEMPT]


def _bad_annotations(ann: ast.expr) -> list[str]:
    """契约注解里不允许裸 Any 或未加下标的 list/dict。"""
    bad: list[str] = []

    def visit(node: ast.expr, *, subscripted_container: bool = False) -> None:
        if isinstance(node, ast.Name):
            if node.id == "Any":
                bad.append("Any")
            elif node.id in ("list", "dict") and not subscripted_container:
                bad.append(node.id)
            return
        if isinstance(node, ast.Subscript):
            visit(node.slice)
            return
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                visit(child)

    visit(ann)
    return bad


def _annotation_names(fn: ast.FunctionDef) -> list[str]:
    args = fn.args
    anns: list[ast.expr] = [
        arg.annotation
        for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]
        if arg.annotation is not None
    ]
    if args.vararg and args.vararg.annotation is not None:
        anns.append(args.vararg.annotation)
    if args.kwarg and args.kwarg.annotation is not None:
        anns.append(args.kwarg.annotation)
    if fn.returns is not None:
        anns.append(fn.returns)
    return [bad for ann in anns for bad in _bad_annotations(ann)]


def test_all_contract_paths_lowercase_and_declared() -> None:
    infos = services()
    assert len(infos) >= 150
    assert len({info.path for info in infos}) == len(infos)
    for info in infos:
        assert info.path == info.path.lower(), info.path
        assert info.path.split(".")[0] == info.owner


def test_contract_modules_do_not_import_business_modules_at_runtime() -> None:
    violations: list[str] = []
    for path in _contract_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.If):
                test = node.test
                if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
                    continue
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module]
            else:
                continue
            for mod in mods:
                top = mod.split(".")[0]
                if mod == "aris.core" or mod.startswith("aris.core."):
                    continue
                if mod == "aris.service" or mod.startswith("aris.service."):
                    continue
                if top in sys.stdlib_module_names:
                    continue
                violations.append(f"{path.name}: {mod}")
    assert not violations, violations


def test_contract_signatures_have_no_bare_any_or_container_names() -> None:
    violations: list[str] = []
    for path in _contract_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                bad = [n for n in _annotation_names(node) if n in FORBIDDEN_ANNOTATIONS]
                if bad:
                    violations.append(f"{path.name}:{node.lineno}:{node.name}:{bad}")
    assert not violations, violations


def test_no_old_string_bus_api_in_source() -> None:
    violations: list[str] = []
    for path in sorted(ROOT.rglob("*.py")):
        if "__pycache__" in str(path):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name) and f.id in OLD_API:
                    violations.append(f"{path}:{node.lineno}: {f.id}(...)")
                if (
                    isinstance(f, ast.Attribute)
                    and f.attr in OLD_API
                    and isinstance(f.value, ast.Name)
                    and f.value.id in ("bus", "core")
                ):
                    violations.append(f"{path}:{node.lineno}: {f.value.id}.{f.attr}(...)")
            if isinstance(node, ast.ImportFrom) and node.module in ("aris.core", "aris.core.bus"):
                violations.extend(
                    f"{path}:{node.lineno}: from {node.module} import {alias.name}"
                    for alias in node.names
                    if alias.name in OLD_API
                )
    assert not violations, violations


def test_contract_module_import_is_side_effect_free() -> None:
    """所有契约模块都随 bus 包导入，声明清单应不依赖模块开关。"""
    infos = services()
    owners = {info.owner for info in infos}
    expected = (
        "core",
        "memory",
        "store",
        "inference",
        "platforms",
        "behavior",
        "character",
        "chat",
        "knowledge",
        "backup",
        "webui",
    )
    for owner in expected:
        assert owner in owners, owner
