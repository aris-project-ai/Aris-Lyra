"""搜索引擎注册表：有序 + 可增删（v1.0.0-plan §4.5 / §3.5）。

落点 `<data>/config/search_engines.toml`（全局文件，与 providers.toml 同性质）：

```toml
[[engines]]
id = "bing"
kind = "builtin"
enabled = true

[[engines]]
id = "tavily"
kind = "api"
base_url = "https://api.tavily.com"
api_key_env = "TAVILY_API_KEY"
```

规则（契约见 docs/process/v1.0.0-plan.md §4.5）：

- **写盘顺序 = fallback 顺序**；`auto` 是页面固定第一条（不落盘），只表达
  「按查询语言分流」（含中文走 Tavily，其它走 Bing）；
- 内置 Bing 不可删除、可禁用；内置 Tavily / Exa 可删除；用户新建的 `user-*` 可删；
- `api` 是 Tavily 兼容协议：`base_url` + `api_key_env`（**只写环境变量名**）；
- `mcp` 走 `<data>/config/mcp.toml` 的 `server` + `tool`，未连接时不可用（不参与兜底，
  也不算搜索失败）。

本模块只做注册表读写与可用性判定；引擎调用与尝试循环见 `base.py` / `engines.py`。
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

import tomli_w
from loguru import logger

from aris.i18n import t
from aris.infra import paths
from aris.infra.toml import config_path

# 注册表文件名（全局文件；种子模板随包）
CONFIG_NAME = "search_engines.toml"

# 引擎来源：内置直连 / Tavily 兼容 API / MCP
KIND_BUILTIN = "builtin"
KIND_API = "api"
KIND_MCP = "mcp"
KINDS = (KIND_BUILTIN, KIND_API, KIND_MCP)

# 内置引擎 id（Bing 不可删；Tavily / Exa 可删）
BING_ID = "bing"
TAVILY_ID = "tavily"
EXA_ID = "exa"

# auto 固定项：不写进注册表，只参与顺序解析
AUTO_ID = "auto"

# id 合法字符：小写字母、数字、连字符、下划线；1..32 位
_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
# 用户新建 id：user-<slug>（总长 ≤ 32）
_USER_ID_RE = re.compile(r"user-[a-z0-9][a-z0-9_-]{0,27}")
# 环境变量名：大写字母开头，只含大写 / 数字 / 下划线
_ENV_RE = re.compile(r"[A-Z][A-Z0-9_]*")
# MCP server 名约束（与 mcp.toml 一致）
_SERVER_RE = re.compile(r"[a-z0-9_-]{1,32}")


@dataclass
class SearchEngine:
    """注册表里的一个搜索引擎条目。"""

    id: str
    kind: str
    enabled: bool = True
    base_url: str = ""
    api_key_env: str = ""
    server: str = ""
    tool: str = ""

    def to_dict(self) -> dict[str, object]:
        """序列化成写盘用的扁平 dict（空参数省略）。"""
        data: dict[str, object] = {
            "id": self.id,
            "kind": self.kind,
            "enabled": self.enabled,
        }
        for key in ("base_url", "api_key_env", "server", "tool"):
            value = getattr(self, key)
            if value:
                data[key] = value
        return data


@dataclass(frozen=True)
class Availability:
    """引擎当前是否可用（不可用时给用户可见原因）。"""

    available: bool
    reason: str = ""


def default_engines() -> list[SearchEngine]:
    """内置默认注册表（与种子模板一致）。"""
    return [
        SearchEngine(id=BING_ID, kind=KIND_BUILTIN),
        SearchEngine(
            id=TAVILY_ID,
            kind=KIND_API,
            base_url="https://api.tavily.com",
            api_key_env="TAVILY_API_KEY",
        ),
        SearchEngine(
            id=EXA_ID,
            kind=KIND_MCP,
            server="exa",
            tool="web_search_exa",
        ),
    ]


def registry_path() -> Path:
    """用户可写的注册表路径（`<data>/config/search_engines.toml`）。"""
    return paths.config_dir() / CONFIG_NAME


# ---------- 读写 ----------


def load_engines() -> list[SearchEngine]:
    """读注册表；文件缺失 / 损坏按内置默认处理（宽容降级 + warning）。"""
    path = config_path(CONFIG_NAME)
    if path is None:
        return default_engines()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logger.warning(f"搜索引擎注册表读取失败（{path}）：{exc}，按内置默认处理")
        return default_engines()
    return _normalize(_parse_entries(data.get("engines"), path))


def _parse_entries(raw: object, path: Path) -> list[SearchEngine]:
    """把 `[[engines]]` 数组解析成条目表；单条非法只丢该条。"""
    if raw is None:
        return default_engines()
    if not isinstance(raw, list):
        logger.warning(f"搜索引擎注册表 {path} 的 engines 不是数组，按内置默认处理")
        return default_engines()
    engines: list[SearchEngine] = []
    for item in raw:
        if not isinstance(item, dict):
            logger.warning(f"搜索引擎注册表 {path} 含非表条目，已跳过")
            continue
        engine = _from_dict(item)
        if engine is not None:
            engines.append(engine)
    return engines


def _from_dict(item: dict) -> SearchEngine | None:
    """单条 dict → SearchEngine；id 非法 / 与 auto 冲突的直接跳过。"""
    engine_id = str(item.get("id", "")).strip()
    if not _ID_RE.fullmatch(engine_id):
        logger.warning(f"搜索引擎条目 id 非法（{engine_id!r}），已跳过")
        return None
    if engine_id == AUTO_ID:
        logger.warning("auto 是固定项，不应写进 search_engines.toml；已跳过该条")
        return None
    return SearchEngine(
        id=engine_id,
        kind=str(item.get("kind", "")).strip(),
        enabled=bool(item.get("enabled", True)),
        base_url=str(item.get("base_url", "")).strip(),
        api_key_env=str(item.get("api_key_env", "")).strip(),
        server=str(item.get("server", "")).strip(),
        tool=str(item.get("tool", "")).strip(),
    )


def _normalize(engines: list[SearchEngine]) -> list[SearchEngine]:
    """去重 + 保证内置 Bing 存在（顺序保持写盘顺序）。"""
    seen: set[str] = set()
    out: list[SearchEngine] = []
    for engine in engines:
        if engine.id in seen:
            logger.warning(f"搜索引擎注册表含重复 id {engine.id}，只保留第一条")
            continue
        seen.add(engine.id)
        if engine.id == BING_ID and engine.kind != KIND_BUILTIN:
            logger.warning("内置 Bing 的 kind 必须是 builtin，已按 builtin 处理")
            engine.kind = KIND_BUILTIN
        out.append(engine)
    if BING_ID not in seen:
        logger.warning("搜索引擎注册表缺少内置 Bing，已自动补到第一位")
        out.insert(0, SearchEngine(id=BING_ID, kind=KIND_BUILTIN))
    return out


def save_engines(engines: list[SearchEngine]) -> None:
    """按列表顺序写回注册表（原子替换，顺序即 fallback 顺序）。"""
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = tomli_w.dumps({"engines": [engine.to_dict() for engine in engines]})
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


# ---------- 顺序与可用性 ----------


def has_cjk(text: str) -> bool:
    """是否含中日韩统一表意文字（auto 分流用）。"""
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def auto_target(query: str, engines: list[SearchEngine]) -> str | None:
    """auto 分流目标：含中文优先 Tavily，其它优先 Bing；目标不存在 / 禁用时不分流。"""
    wanted = TAVILY_ID if has_cjk(query) else BING_ID
    for engine in engines:
        if engine.id == wanted and engine.enabled:
            return wanted
    return None


def resolve_order(engines: list[SearchEngine], query: str) -> list[SearchEngine]:
    """按注册表顺序解析本次尝试顺序（auto 分流目标提到最前）。"""
    enabled = [engine for engine in engines if engine.enabled]
    target = auto_target(query, enabled)
    if target is None:
        return enabled
    first = [engine for engine in enabled if engine.id == target]
    rest = [engine for engine in enabled if engine.id != target]
    return first + rest


def availability(engine: SearchEngine) -> Availability:
    """引擎当前可用性（禁用态单独由调用方判断，这里只看运行时条件）。"""
    if engine.kind == KIND_BUILTIN:
        if engine.id == BING_ID:
            return Availability(True)
        return Availability(False, t("search.status.builtin_unknown", id=engine.id))
    if engine.kind == KIND_API:
        if not engine.base_url:
            return Availability(False, t("search.status.missing_base_url"))
        return Availability(True)
    if engine.kind == KIND_MCP:
        return _mcp_availability(engine)
    return Availability(False, t("search.status.unknown_kind", kind=engine.kind or "（空）"))


def _mcp_availability(engine: SearchEngine) -> Availability:
    """MCP 引擎可用性：server 已配置且已连接（模块没装 = 不可用，不记失败）。"""
    from aris.core import call, has_service

    if not engine.server:
        return Availability(False, t("search.status.missing_server"))
    if not engine.tool:
        return Availability(False, t("search.status.missing_tool"))
    if not has_service("mcp.status"):
        return Availability(False, t("search.status.mcp_off"))
    try:
        info = call("mcp.status") or {}
    except Exception as exc:  # noqa: BLE001 —— mcp 坏了只影响该引擎，不连坐搜索主链路
        return Availability(False, t("search.status.mcp_error", error=exc))
    servers = info.get("servers") if isinstance(info, dict) else None
    state = (servers or {}).get(engine.server)
    if not isinstance(state, dict):
        return Availability(False, t("search.status.mcp_missing", server=engine.server))
    status = str(state.get("status") or "")
    if status == "已连接":
        return Availability(True)
    detail = str(state.get("detail") or "")
    reason = t("search.status.mcp_state", status=status or "未连接")
    if detail:
        reason = f"{reason}：{detail}"
    return Availability(False, reason)


def removable(engine: SearchEngine) -> bool:
    """该条目是否可删（内置 Bing 不可删；其余含内置 Tavily / Exa 都可删）。"""
    return engine.id != BING_ID


# ---------- 总线服务（WebUI 搜索顺序页读写） ----------


def list_view() -> list[dict[str, object]]:
    """列出注册表条目 + 可用性（供搜索顺序页渲染）。"""
    view: list[dict[str, object]] = []
    for engine in load_engines():
        state = availability(engine)
        view.append(
            {
                "id": engine.id,
                "kind": engine.kind,
                "enabled": engine.enabled,
                "base_url": engine.base_url,
                "api_key_env": engine.api_key_env,
                "server": engine.server,
                "tool": engine.tool,
                "available": state.available,
                "reason": state.reason,
                "removable": removable(engine),
            }
        )
    return view


def reorder(order: list[str]) -> dict[str, object]:
    """按给定 id 顺序重写注册表（必须覆盖全部条目，不允许未知项）。"""
    engines = load_engines()
    known = [engine.id for engine in engines]
    if len(order) != len(known) or set(order) != set(known):
        return _error(t("search.err.order_mismatch"))
    by_id = {engine.id: engine for engine in engines}
    save_engines([by_id[engine_id] for engine_id in order])
    return _ok()


def toggle(engine_id: str) -> dict[str, object]:
    """切换一个引擎的启用态（Bing 也允许禁用；auto 不落盘不在此列）。"""
    engines = load_engines()
    for engine in engines:
        if engine.id == engine_id:
            engine.enabled = not engine.enabled
            save_engines(engines)
            return _ok()
    return _error(t("search.err.unknown_engine", id=engine_id))


def delete(engine_id: str) -> dict[str, object]:
    """删除一个引擎（内置 Bing 不可删）。"""
    engines = load_engines()
    target = next((engine for engine in engines if engine.id == engine_id), None)
    if target is None:
        return _error(t("search.err.unknown_engine", id=engine_id))
    if not removable(target):
        return _error(t("search.err.builtin_immutable", id=engine_id))
    save_engines([engine for engine in engines if engine.id != engine_id])
    return _ok()


def add(payload: dict[str, object]) -> dict[str, object]:
    """新建用户引擎（只支持 Tavily 兼容 api / mcp）。"""
    engine_id = str(payload.get("id", "")).strip()
    kind = str(payload.get("kind", "")).strip()
    if not _USER_ID_RE.fullmatch(engine_id):
        return _error(t("search.err.invalid_id"))
    if kind not in (KIND_API, KIND_MCP):
        return _error(t("search.err.kind"))
    engines = load_engines()
    if any(engine.id == engine_id for engine in engines):
        return _error(t("search.err.duplicate_id", id=engine_id))

    engine = SearchEngine(id=engine_id, kind=kind)
    if kind == KIND_API:
        base_url = str(payload.get("base_url", "")).strip()
        if not base_url.startswith(("http://", "https://")):
            return _error(t("search.err.base_url"))
        api_key_env = str(payload.get("api_key_env", "")).strip()
        if api_key_env and not _ENV_RE.fullmatch(api_key_env):
            return _error(t("search.err.api_key_env"))
        engine.base_url = base_url
        engine.api_key_env = api_key_env
    else:
        server = str(payload.get("server", "")).strip()
        tool = str(payload.get("tool", "")).strip()
        if not _SERVER_RE.fullmatch(server):
            return _error(t("search.err.server"))
        if not tool:
            return _error(t("search.err.tool"))
        engine.server = server
        engine.tool = tool

    engines.append(engine)
    save_engines(engines)
    return _ok()


def _ok() -> dict[str, object]:
    """总线服务统一返回：成功。"""
    return {"ok": True, "message": ""}


def _error(message: str) -> dict[str, object]:
    """总线服务统一返回：失败（message 已是用户可见文案）。"""
    logger.warning(f"搜索引擎注册表操作失败：{message}")
    return {"ok": False, "message": message}


def register_search_services() -> None:
    """注册搜索注册表的模块级总线服务（由 behavior.register() 调用）。"""
    from aris.core import provide

    provide("search.engines.list", list_view)
    provide("search.engines.reorder", reorder)
    provide("search.engines.toggle", toggle)
    provide("search.engines.delete", delete)
    provide("search.engines.add", add)


__all__ = [
    "AUTO_ID",
    "BING_ID",
    "CONFIG_NAME",
    "EXA_ID",
    "KINDS",
    "KIND_API",
    "KIND_BUILTIN",
    "KIND_MCP",
    "TAVILY_ID",
    "Availability",
    "SearchEngine",
    "add",
    "auto_target",
    "availability",
    "default_engines",
    "delete",
    "has_cjk",
    "list_view",
    "load_engines",
    "register_search_services",
    "registry_path",
    "removable",
    "reorder",
    "resolve_order",
    "save_engines",
    "toggle",
]
