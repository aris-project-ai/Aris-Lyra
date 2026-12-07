"""搜索引擎池基础设施：归一化 Result、失败元数据、冷却与尝试循环。

引擎池契约（2026-10-25 定形，2026-12 接入 §4.5 注册表）：

- 引擎只吐归一化 `Result`（url / title / content / published），**壳层
  （tools/web_search.py）统一渲染 markdown**——引擎不做格式化；
- `EngineFailure` 自带 `provider` 元数据（模型与 WebUI 都知道谁出的错）；
- **429 冷却**：HTTP 429 时解析 `retry-after`，冷却中的引擎直接跳过（不算失败）；
- **顺序即 fallback 顺序**：读 `search_engines.toml`（`registry.py`），`auto` 按查询语言分流；
- **MCP 不可用不参与兜底**：server 未连接时该引擎缺席，不计入搜索失败；
- **attempted 防回环**：单次查询内每个引擎只试一次（没有跨会话状态设施）。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC

from loguru import logger

from aris.infra.toml import load_config

from ..conf import SearchConfig
from . import registry

# 429 无 retry-after（或解析失败）时的默认冷却秒数
COOLDOWN_DEFAULT_SECONDS = 60.0


@dataclass
class Result:
    """一条归一化搜索结果（引擎产出，壳层渲染）。

    url 为空 = 该条没有可点开的链接（如 MCP 型引擎出纯文本摘要），web_open 不收它。
    """

    url: str = ""
    title: str = ""
    content: str = ""
    # 发布时间（引擎给得出就填，如 Tavily publishedDate / Bing 日期标签）
    published: str = ""


class EngineFailure(Exception):
    """单引擎失败（带 provider 元数据，供壳层与错误 JSON 归档）。"""

    def __init__(self, provider: str, reason: str, *, status: int = 0) -> None:
        super().__init__(f"{provider}: {reason}")
        self.provider = provider
        self.reason = reason
        self.status = status
        # 429 时由引擎顺手带上响应头里的原始 retry-after（秒数或 HTTP 日期串）
        self.retry_after: str | None = None

    def with_retry_after(self, raw: str | None) -> EngineFailure:
        self.retry_after = raw
        return self


class SearchAllFailed(Exception):
    """全部引擎失败；failures 是 [(provider, 原因)]，壳层转成错误 JSON。"""

    def __init__(self, failures: list[tuple[str, str]]) -> None:
        text = "；".join(f"{provider}（{reason}）" for provider, reason in failures)
        super().__init__(text or "没有可用引擎")
        self.failures = failures


# 模块级单例：web_search 壳层的历史符号 `_search_config` 指向它（测试与 toml 覆写共享同一份）
search_config = load_config(SearchConfig(), "search.toml")

# 冷却表：provider → 解禁时刻（monotonic）；进程内状态，重启即清
_cooldown_until: dict[str, float] = {}


def engine_cooling(provider: str) -> float:
    """该引擎还在冷却多久（0 = 不冷却）。"""
    until = _cooldown_until.get(provider, 0.0)
    return max(0.0, until - time.monotonic())


def apply_cooldown(provider: str, failure: EngineFailure) -> None:
    """按失败元数据写冷却：429 → 解析 retry-after（缺省 COOLDOWN_DEFAULT_SECONDS）。"""
    if failure.status != 429:
        return
    seconds = _parse_retry_after(failure.retry_after) or COOLDOWN_DEFAULT_SECONDS
    _cooldown_until[provider] = time.monotonic() + seconds
    logger.warning(f"搜索引擎 {provider} 被限流（429），冷却 {seconds:.0f}s")


def _parse_retry_after(raw: str | None) -> float | None:
    """解析 retry-after 头：秒数（"120"）或 HTTP 日期（RFC 7231）两种格式。"""
    if not raw:
        return None
    raw = raw.strip()
    try:
        return float(raw)
    except ValueError:
        pass
    try:
        from datetime import datetime
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(raw)
        if isinstance(when, datetime):
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            # parsedate_to_datetime 在 3.13 内部用 system tz 修正存在争议，算差值即可
            return max(0.0, (when - datetime.now(tz=UTC)).total_seconds())
    except Exception:  # noqa: BLE001 —— 头格式千奇百怪，解析失败就按缺省冷却
        return None
    return None


def ordered_engines(query: str) -> list[tuple[str, Callable[..., list[Result]]]]:
    """本次查询的引擎尝试顺序（注册表顺序 + auto 分流；不可用 / 禁用的缺席）。

    MCP 型引擎 server 未连接时**不进尝试序列**（否则每轮搜索都白等）；
    api 型缺 key 不在此处拦（keyless / 401 留给调用层判定）。
    """
    table = our_engines()
    out: list[tuple[str, Callable[..., list[Result]]]] = []
    for engine in registry.resolve_order(registry.load_engines(), query):
        fn = table.get(engine.id)
        if fn is None:
            # 不可用引擎只在 debug 留痕：它不参与兜底，也不算搜索失败
            logger.debug(f"搜索引擎 {engine.id} 本轮不可用，已跳过")
            continue
        out.append((engine.id, fn))
    return out


def attempt_search(query: str) -> tuple[str, list[Result], list[tuple[str, str]]]:
    """按序尝试引擎，成功即返回 ``(provider, results, prior_failures)``。

    - 冷却中的引擎跳过（**不算失败**，不写 failures）；
    - 其它失败记 warning 后试下一个（写 failures，模型可见）；
    - 单次查询内每个引擎只试一次（attempted 防回环）；
    - 全部失败抛 `SearchAllFailed`（壳层转错误 JSON，宽容降级）；
    - 成功时 ``prior_failures`` 是排在前面已尝试失败的引擎记录。
    """
    attempted: set[str] = set()
    failures: list[tuple[str, str]] = []
    count = search_config.results_count
    timeout = search_config.timeout_seconds

    for provider, fn in ordered_engines(query):
        if provider in attempted:  # pragma: no cover —— ordered_engines 不会重复
            continue
        attempted.add(provider)
        if engine_cooling(provider) > 0:
            # 契约：冷却中直接跳过，不记成搜索失败
            logger.debug(f"搜索引擎 {provider} 冷却中，已跳过")
            continue
        try:
            results = fn(query, count=count, timeout=timeout)
        except EngineFailure as exc:
            logger.warning(f"搜索引擎 {provider} 失败：{exc.reason}")
            failures.append((provider, exc.reason))
            apply_cooldown(provider, exc)
            continue
        except Exception as exc:  # noqa: BLE001 —— 任何引擎内部失败都不连坐
            reason = str(exc) or type(exc).__name__
            logger.warning(f"搜索引擎 {provider} 异常：{reason}")
            failures.append((provider, reason))
            continue
        if not results:
            logger.warning(f"搜索引擎 {provider} 无搜索结果")
            failures.append((provider, "无搜索结果"))
            continue
        return provider, results, failures
    raise SearchAllFailed(failures)


# ── 引擎可用性门控 ──


def our_engines() -> dict[str, Callable[..., list[Result]]]:
    """当前可用的引擎表 id → 调用函数（冷却判定在 attempt_search，不在此处）。"""
    table: dict[str, Callable[..., list[Result]]] = {}
    for engine in registry.load_engines():
        if not engine.enabled:
            continue
        if not registry.availability(engine).available:
            continue
        fn = _engine_callable(engine)
        if fn is not None:
            table[engine.id] = fn
    return table


def _engine_callable(engine: registry.SearchEngine) -> Callable[..., list[Result]] | None:
    """按 kind 取引擎实现（builtin 直连 / Tavily 兼容 api / 通用 mcp）。"""
    from .engines import bing_search, mcp_search, tavily_compatible_search

    if engine.kind == registry.KIND_BUILTIN:
        if engine.id == registry.BING_ID:
            return bing_search
        return None
    if engine.kind == registry.KIND_API:
        return lambda query, *, count, timeout: tavily_compatible_search(
            engine, query, count=count, timeout=timeout
        )
    if engine.kind == registry.KIND_MCP:
        return lambda query, *, count, timeout: mcp_search(
            engine, query, count=count, timeout=timeout
        )
    return None
