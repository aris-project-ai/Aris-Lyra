"""import 边界守门（AGENTS.md §6）：跨业务模块必须走 CMCB，不得直接 import。

只查「跨业务模块直接 import」，不管 mypy（mypy 仍只查 core + store）。
放行：
- 同模块内部（`from . import ...` / `from .xxx import ...`）；
- `aris.core` / `aris.infra`（总线、类型引用、配置、路径、日志）；
- 组装根 `cli` / `serve`（它们本来就要拉起各模块）；
- `knowledge` / `memory` → `store` 的**迁移登记**（`store.migrate` / `store.embedding`），
  这是基础设施注册，不是业务调用；
- `from .. import __version__`（包根）。

禁止：
- 业务模块之间互相 import（`behavior` / `chat` / `webui` / `character` / `mcp` /
  `inference` / `platforms` / `autorun` / `voice` / `knowledge` / `memory` / `store` 之间）；
- 任何模块 import `aris.serve`（`cli` 入口与测试除外）。

实现：AST 静态扫描，处理绝对 import（`from aris.xxx`）与相对 import（`from ..xxx`）。

另有一条同类的守门 `test_relative_imports_resolve`：相对导入的**层级**必须对——
逐条真实解析到模块与名字。边界检查只看「越没越界」，看不出「多写了一个点」。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "aris"

# 业务模块顶层包名（不含 core / infra / cli / serve / csrc）
BUSINESS_MODULES = {
    "behavior",
    "chat",
    "webui",
    "character",
    "mcp",
    "inference",
    "platforms",
    "autorun",
    "voice",
    "knowledge",
    "memory",
    "store",
}

# 允许的目标顶层包
ALLOWED_TARGETS = {"core", "infra", "csrc", "service"}

# 允许的跨模块迁移登记：(src_module, target_module, target_module_path)
MIGRATION_ALLOWLIST = {
    ("chat", "store", "store.migrate"),  # S6：chat 建表迁移（chat 非可关模块，import 即登记）
    ("knowledge", "store", "store.migrate"),
    ("knowledge", "store", "store.embedding"),
    ("memory", "store", "store.migrate"),
    ("platforms", "store", "store.migrate"),  # S9：入站去重表迁移
    ("autorun", "store", "store.migrate"),  # S11.2：autorun 单表迁移
}

# 允许的跨模块依赖注入 / 运行时单例（AGENTS §6「不走总线的边界」）
RUNTIME_ALLOWLIST = {
    ("chat", "behavior"),  # chat 注入 behavior 的 agent loop / runtime 单例
}


def _top_package(file: Path) -> str:
    parts = file.relative_to(SRC).parts
    if len(parts) == 1 and parts[0].endswith(".py"):
        return parts[0][: -len(".py")]
    return parts[0]


def _resolve_target(file: Path, node: ast.ImportFrom) -> str | None:
    """把 import 目标解析成 aris 下的模块路径（点分），无法解析返回 None。"""
    if node.level == 0:
        if node.module is None:
            return None
        if not node.module.startswith("aris"):
            return None
        return node.module

    # 相对 import：以文件所在包为基准上溯 level-1 层
    base = list(file.relative_to(SRC).parent.parts)
    up = node.level - 1
    if up > len(base):
        return None
    base = base[: len(base) - up] if up else base
    if node.module:
        base.extend(node.module.split("."))
    return "aris" + ("." + ".".join(base) if base else "")


def _check_file(file: Path) -> list[str]:
    src_module = _top_package(file)
    tree = ast.parse(file.read_text(encoding="utf-8"), filename=str(file))
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if not alias.name.startswith("aris"):
                    continue
                target = alias.name
                _record(file, node.lineno, src_module, target, alias.name, violations)
        elif isinstance(node, ast.ImportFrom):
            target = _resolve_target(file, node)
            if target is None:
                continue
            text = f"from {'.' * node.level}{node.module or ''} import ..."
            _record(file, node.lineno, src_module, target, text, violations)

    return violations


def _record(
    file: Path,
    lineno: int,
    src_module: str,
    target: str,
    text: str,
    violations: list[str],
) -> None:
    target_parts = target.split(".")
    if target_parts[0] != "aris":
        return
    if len(target_parts) == 1:
        return  # from .. import __version__
    target_module = target_parts[1]
    target_path = ".".join(target_parts[1:])

    # 同模块、core/infra、组装根一律放行
    if target_module == src_module or target_module in ALLOWED_TARGETS:
        return
    # config_registry 是配置事实入口（load_all 的固定清单），只读各模块 conf.py，
    # 不跑启动步骤；它需要列出 serve / webui 等全局配置，因此等同组装根放行。
    if src_module in {"cli", "serve", "config_registry"}:
        return

    # serve 是启动器不是库：任何模块不得 import aris.serve
    if target_module == "serve":
        violations.append(
            f"{file}:{lineno}: {text} -> aris.serve（启动器不是库，只有 cli 入口与测试可 import）"
        )
        return

    # 跨业务模块：放行迁移登记与运行时依赖注入
    if target_module in BUSINESS_MODULES and src_module in BUSINESS_MODULES:
        if (src_module, target_module, target_path) in MIGRATION_ALLOWLIST:
            return
        if (src_module, target_module) in RUNTIME_ALLOWLIST:
            return
        violations.append(
            f"{file}:{lineno}: {text} -> aris.{target_path}"
            f"（跨业务模块 import，请改走 CMCB：provide / call）"
        )


@pytest.mark.parametrize("file", sorted(SRC.rglob("*.py")))
def test_import_boundaries(file: Path) -> None:
    violations = _check_file(file)
    assert not violations, "\n".join(violations)


def _type_checking_spans(tree: ast.AST) -> list[tuple[int, int]]:
    """`if TYPE_CHECKING:` 块的行号区间——那里的名字运行期不存在，不核对。"""
    spans: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        guarded = (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
            isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
        )
        if guarded:
            spans.append((node.lineno, node.end_lineno or node.lineno))
    return spans


@pytest.mark.parametrize("file", sorted(SRC.rglob("*.py")))
def test_relative_imports_resolve(file: Path) -> None:
    """相对导入必须真的解析得到：模块导得进、名字取得到。

    ruff 不解析导入，mypy 只查 core + store，层级写错（`from ....x import y` 多一个点）
    没有任何检查能拦——Matrix 同步循环就因此一条入站都处理不了。这里逐条用 importlib
    真实解析，不靠字面推断。
    """
    import importlib
    import importlib.util

    tree = ast.parse(file.read_text(encoding="utf-8"), filename=str(file))
    guarded = _type_checking_spans(tree)
    pkg_parts = file.relative_to(SRC).parts[:-1]
    package = "aris" + ("." + ".".join(pkg_parts) if pkg_parts else "")
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        if any(start <= node.lineno <= end for start, end in guarded):
            continue
        text = f"from {'.' * node.level}{node.module or ''} import ..."
        try:
            target = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            module = importlib.import_module(target)
        except Exception as exc:  # noqa: BLE001 —— 导入失败本身就是这里要报的问题
            problems.append(f"{file}:{node.lineno}: {text} -> {exc!r}")
            continue
        for alias in node.names:
            if alias.name == "*":
                continue
            if hasattr(module, alias.name):
                continue
            # `from . import submodule`：子模块在被 import 前还不是包属性，再试一次按模块导
            try:
                importlib.import_module(f"{target}.{alias.name}")
            except Exception as exc:  # noqa: BLE001
                problems.append(
                    f"{file}:{node.lineno}: {text} -> {target} 里没有 {alias.name}（{exc!r}）"
                )
    assert not problems, "\n".join(problems)
