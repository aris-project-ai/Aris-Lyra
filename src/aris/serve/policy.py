"""S10.6 启动策略判据：只按「不依赖 PG 的本地事实」计算是否预拉重资源。

PG 还没起时无法从库里查消费者，所以判据全部来自配置文件与 <data>/ 目录：
- PG：启用平台且有账号 / 启用知识库且有源文件 / 角色绑定 full 记忆库；
- 记忆：有角色绑定记忆库（lite 也算，但只有 full 触发 PG）；
- 本地模型运行时（embedding 预热）：有 full 记忆库或知识库文档且 inference / store 启用。
`pgdata/` 是否存在不是消费者：用户撤销绑定、关掉知识库后不应再拉 PG。
WebUI 不算 PG 消费者（离了 PG 可降级运行）；对话历史不预先算消费者（走 lazy 排队等待）。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field

from ..infra import paths
from ..infra.modules import module_enabled
from ..infra.toml import config_path
from .conf import StartupMode


@dataclass(frozen=True)
class StartupDecision:
    """三类重资源在 serve 启动期是否预拉，以及可读判定理由。"""

    pg: bool
    embed: bool
    memory: bool
    reasons: dict[str, str] = field(default_factory=dict)


def _platform_accounts() -> list[str]:
    """配置了且未禁用的消息平台账号 id（去重表在 PG）。"""
    path = config_path("platforms.toml")
    if path is None or not path.is_file():
        return []
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError, OSError:
        return []
    return [
        str(entry["id"])
        for entry in data.get("accounts", [])
        if isinstance(entry, dict) and entry.get("enabled", True) and entry.get("id")
    ]


def _knowledge_sources() -> list[str]:
    """<data>/knowledge/ 下受支持的源文件（知识库文档落盘即视为消费者）。"""
    from ..knowledge.loaders import SUPPORTED_SUFFIXES

    root = paths.data_root() / "knowledge"
    if not root.is_dir():
        return []
    return sorted(
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES
    )


def _character_libraries() -> dict[str, str]:
    """cid → library_id（从角色 character.toml 读，不连 PG）。"""
    root = paths.characters_dir()
    if not root.is_dir():
        return {}
    bound: dict[str, str] = {}
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        toml = entry / "character.toml"
        if not toml.is_file():
            continue
        try:
            with toml.open("rb") as f:
                data = tomllib.load(f)
        except tomllib.TOMLDecodeError, OSError:
            continue
        library_id = str(data.get("library_id") or "").strip()
        if library_id:
            bound[entry.name] = library_id
    return bound


def _lite_libraries() -> set[str]:
    """<data>/memory/libraries/*.sqlite 对应的 library_id 集合。"""
    root = paths.memory_dir() / "libraries"
    if not root.is_dir():
        return set()
    return {p.stem for p in root.glob("*.sqlite") if p.is_file()}


def decide_startup(mode: StartupMode) -> StartupDecision:
    """按策略与本地消费者事实算出启动期是否预拉三类重资源。"""
    if mode == StartupMode.ALWAYS:
        return StartupDecision(
            pg=True,
            embed=True,
            memory=True,
            reasons={"mode": "always（每次启动都拉起）"},
        )
    if mode == StartupMode.LAZY:
        return StartupDecision(
            pg=False,
            embed=False,
            memory=False,
            reasons={
                "mode": "lazy（首次使用时拉起）",
                "pg": "lazy，首次使用时启动",
                "embed": "lazy，首次使用时启动",
                "memory": "lazy，首次使用时启动",
            },
        )

    accounts = _platform_accounts() if module_enabled("platforms") else []
    sources = _knowledge_sources() if module_enabled("knowledge") else []
    bound = _character_libraries() if module_enabled("memory") else {}
    lite = _lite_libraries()
    full = {cid: lid for cid, lid in bound.items() if lid not in lite}

    pg_consumers: list[str] = []
    if accounts:
        pg_consumers.append(f"平台账号 {len(accounts)} 个")
    if sources:
        pg_consumers.append(f"知识库源文件 {len(sources)} 个")
    if full:
        pg_consumers.append(f"full 记忆库绑定 {len(full)} 个")

    store_on = module_enabled("store")
    pg = store_on and bool(pg_consumers)
    memory = bool(bound)
    embed = store_on and module_enabled("inference") and bool(sources or full)
    return StartupDecision(
        pg=pg,
        embed=embed,
        memory=memory,
        reasons={
            "mode": "on_demand",
            "pg": "、".join(pg_consumers) if pg else "无消费者（待用）",
            "embed": "知识库或 full 记忆库消费者" if embed else "无消费者（待用）",
            "memory": f"角色绑定记忆库 {len(bound)} 个" if memory else "无绑定（待用）",
        },
    )


__all__ = ["StartupDecision", "decide_startup"]
