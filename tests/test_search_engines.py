"""搜索引擎池用例：注册表 / 顺序 fallback / 冷却 / MCP 门控 / 引擎实现 / 渲染。

覆盖 2026-12 接入 §4.5 注册表后的语义：
- `search_engines.toml` 顺序即 fallback 顺序；auto 按查询语言分流；
- 冷却中的引擎跳过且**不算失败**；其它失败记 warning 后换下一个；
- MCP 型引擎 server 未连接时缺席（不进尝试序列、不记失败）；
- Tavily 兼容 api 引擎按 `base_url` 请求，密钥从 secrets 读取；
- 渲染层：无链接条目不进 RECENT_RESULTS（web_open 的点开依据只收可点开的）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aris.behavior.search import base, registry
from aris.behavior.search.engines import (
    EngineFailure,
    Result,
    mcp_search,
    tavily_compatible_search,
)
from aris.behavior.search.render import RECENT_RESULTS, render_results
from aris.behavior.tools import web_search


@pytest.fixture(autouse=True)
def default_registry(monkeypatch) -> None:
    """用例默认用内置三引擎，不读真实 <data>/config/search_engines.toml。"""
    monkeypatch.setattr(registry, "config_path", lambda name: None)
    base._cooldown_until.clear()
    yield
    base._cooldown_until.clear()


@pytest.fixture
def tmp_registry(tmp_path: Path, monkeypatch) -> Path:
    """把注册表读写都落到临时文件。"""
    path = tmp_path / "search_engines.toml"
    monkeypatch.setattr(registry, "registry_path", lambda: path)
    monkeypatch.setattr(registry, "config_path", lambda name: path if path.exists() else None)
    return path


# ---------- 注册表：默认值 / 顺序 / auto 分流 ----------


def test_default_registry_shape() -> None:
    """内置默认：bing(builtin) / tavily(api) / exa(mcp)，Bing 不可删。"""
    engines = registry.default_engines()
    assert [e.id for e in engines] == ["bing", "tavily", "exa"]
    assert engines[0].kind == registry.KIND_BUILTIN
    assert engines[1].base_url == "https://api.tavily.com"
    assert engines[2].server == "exa" and engines[2].tool == "web_search_exa"
    assert registry.removable(engines[0]) is False
    assert registry.removable(engines[1]) is True


def test_resolve_order_auto_dispatch() -> None:
    """auto 分流：含中文把 Tavily 提到最前，非中文把 Bing 提到最前，其余保持写盘顺序。"""
    engines = registry.default_engines()
    assert [e.id for e in registry.resolve_order(engines, "量子计算进展")] == [
        "tavily",
        "bing",
        "exa",
    ]
    assert [e.id for e in registry.resolve_order(engines, "quantum computing")] == [
        "bing",
        "tavily",
        "exa",
    ]


def test_resolve_order_keeps_file_order_without_auto_target() -> None:
    """auto 目标被禁用时不分流，退回纯写盘顺序。"""
    engines = registry.default_engines()
    engines[1].enabled = False  # tavily 禁用后中文查询没有分流目标
    assert [e.id for e in registry.resolve_order(engines, "量子计算")] == ["bing", "exa"]


def test_load_save_roundtrip_preserves_order(tmp_registry: Path) -> None:
    """写盘顺序原样读回；参数（base_url / server / tool）不丢。"""
    engines = [
        registry.SearchEngine(id="bing", kind="builtin"),
        registry.SearchEngine(
            id="user-demo",
            kind="api",
            enabled=False,
            base_url="https://search.example/v1",
        ),
        registry.SearchEngine(id="exa", kind="mcp", server="exa", tool="web_search_exa"),
    ]
    registry.save_engines(engines)
    loaded = registry.load_engines()
    assert [e.id for e in loaded] == ["bing", "user-demo", "exa"]
    assert loaded[1].enabled is False
    assert loaded[1].base_url == "https://search.example/v1"
    assert loaded[2].server == "exa" and loaded[2].tool == "web_search_exa"


def test_load_missing_bing_is_prepended(tmp_registry: Path) -> None:
    """手改文件删掉 Bing：加载时自动补回第一位（Bing 不可删）。"""
    registry.save_engines([registry.SearchEngine(id="tavily", kind="api")])
    assert [e.id for e in registry.load_engines()] == ["bing", "tavily"]


def test_load_bad_file_falls_back_to_defaults(tmp_registry: Path) -> None:
    """注册表损坏按内置默认处理，不抛异常。"""
    tmp_registry.write_text("not toml", encoding="utf-8")
    assert [e.id for e in registry.load_engines()] == ["bing", "tavily", "exa"]


def test_load_drops_auto_entry(tmp_registry: Path) -> None:
    """auto 是固定项，不写进注册表；误写时跳过。"""
    registry.save_engines(
        [
            registry.SearchEngine(id="auto", kind="builtin"),
            registry.SearchEngine(id="bing", kind="builtin"),
        ]
    )
    assert [e.id for e in registry.load_engines()] == ["bing"]


# ---------- 注册表：增删改校验 ----------


def test_reorder_requires_complete_set(tmp_registry: Path) -> None:
    """顺序输入必须覆盖全部引擎且不含未知项。"""
    assert registry.reorder(["bing", "tavily"]).get("ok") is False
    assert registry.reorder(["bing", "tavily", "exa", "user-x"]).get("ok") is False
    assert registry.reorder(["tavily", "bing", "exa"]).get("ok") is True
    assert [e.id for e in registry.load_engines()] == ["tavily", "bing", "exa"]


def test_delete_rules(tmp_registry: Path) -> None:
    """Bing 不可删；内置 Tavily / Exa 与用户新建可删。"""
    assert registry.delete("bing").get("ok") is False
    assert registry.delete("tavily").get("ok") is True
    assert registry.delete("exa").get("ok") is True
    assert [e.id for e in registry.load_engines()] == ["bing"]


def test_toggle_rules(tmp_registry: Path) -> None:
    """Bing 可禁用；切换后写盘。"""
    assert registry.toggle("bing").get("ok") is True
    assert registry.load_engines()[0].enabled is False
    assert registry.toggle("nope").get("ok") is False


def test_add_validates_payload(tmp_registry: Path) -> None:
    """用户新建只支持 user-* + api / mcp，并校验协议参数。"""
    assert registry.add({"id": "demo", "kind": "api"}).get("ok") is False
    assert registry.add({"id": "user-x", "kind": "builtin"}).get("ok") is False
    assert registry.add({"id": "user-x", "kind": "api"}).get("ok") is False
    assert registry.add({"id": "user-x", "kind": "api", "base_url": "ftp://x"}).get("ok") is False
    assert registry.add({"id": "user-mcp", "kind": "mcp", "server": "exa"}).get("ok") is False
    assert registry.add({"id": "user-x", "kind": "api", "base_url": "https://x"}).get("ok") is True
    assert registry.load_engines()[-1].id == "user-x"
    assert registry.add({"id": "user-x", "kind": "api", "base_url": "https://x"}).get("ok") is False


# ---------- 可用性与尝试循环 ----------


class _FakeStatus:
    """可控的 MCP status 契约替身（bound + 可调用）。"""

    def __init__(self, *, bound: bool = True, result: dict | None = None) -> None:
        self.bound = bound
        self.result = result or {}

    def __call__(self) -> dict:
        return self.result


def test_mcp_availability_reasons(monkeypatch) -> None:
    """MCP 不可用给出原因：模块没装 / 未配置 / 未连接。"""
    engine = registry.SearchEngine(id="exa", kind="mcp", server="exa", tool="t")

    monkeypatch.setattr(registry, "bus_behavior_mcp_status", _FakeStatus(bound=False))
    assert registry.availability(engine).reason

    monkeypatch.setattr(registry, "bus_behavior_mcp_status", _FakeStatus(result={"servers": {}}))
    assert registry.availability(engine).available is False
    assert registry.availability(engine).reason

    monkeypatch.setattr(
        registry,
        "bus_behavior_mcp_status",
        _FakeStatus(result={"servers": {"exa": {"status": "未连接"}}}),
    )
    assert registry.availability(engine).available is False

    monkeypatch.setattr(
        registry,
        "bus_behavior_mcp_status",
        _FakeStatus(result={"servers": {"exa": {"status": "已连接"}}}),
    )
    assert registry.availability(engine).available is True


def test_our_engines_excludes_disabled_and_unavailable(monkeypatch) -> None:
    """禁用引擎与不可用 MCP 不进尝试表。"""
    engines = registry.default_engines()
    engines[0].enabled = False
    monkeypatch.setattr(registry, "load_engines", lambda: engines)
    monkeypatch.setattr(
        registry,
        "_mcp_availability",
        lambda engine: registry.Availability(False, "未连接"),
    )
    table = base.our_engines()
    assert set(table) == {"tavily"}


def test_attempt_search_skips_cooling_without_failure(monkeypatch) -> None:
    """冷却中的引擎直接跳过，不记入 prior_failures（契约：不算失败）。"""
    engines = registry.default_engines()
    monkeypatch.setattr(registry, "load_engines", lambda: engines)
    base._cooldown_until["bing"] = float("inf")

    def _bing(query, *, count, timeout):
        raise AssertionError("冷却中的 bing 不应被调用")

    def _tavily(query, *, count, timeout):
        return [Result(url="https://x", title="T")]

    monkeypatch.setattr(base, "our_engines", lambda: {"bing": _bing, "tavily": _tavily})
    provider, results, prior = base.attempt_search("hello")
    assert provider == "tavily"
    assert results[0].url == "https://x"
    assert prior == []


def test_prior_failures_reported_on_success(monkeypatch) -> None:
    """前面的引擎失败 → 兜底成功，成功结果携带 prior_failures。"""
    engines = registry.default_engines()
    monkeypatch.setattr(registry, "load_engines", lambda: engines)
    engines_table = {
        "bing": lambda q, count, timeout: (_ for _ in ()).throw(
            EngineFailure("bing", "无搜索结果")
        ),
        "tavily": lambda q, count, timeout: [Result(url="https://y", title="兜底")],
    }
    monkeypatch.setattr(base, "our_engines", lambda: engines_table)

    payload = json.loads(web_search._do_web_search("hello"))
    assert payload["engine"] == "tavily"
    failed = payload.get("failed") or []
    assert {"provider": "bing", "error": "无搜索结果"} in failed


def test_cooldown_parses_retry_after() -> None:
    """429 数据：retry-after 秒数 → 冷却落表并倒计时；非 429 不冷却。"""
    base._cooldown_until.clear()
    base.apply_cooldown(
        "tavily", EngineFailure("tavily", "限流", status=429).with_retry_after("120")
    )
    assert base.engine_cooling("tavily") > 0
    base.apply_cooldown("bing", EngineFailure("bing", "超时", status=503))
    assert base.engine_cooling("bing") == 0


def test_all_failed_json_includes_providers(monkeypatch) -> None:
    """全引擎失败：错误 JSON 带 failed 元数据（谁出的错一清二楚）。"""
    engines = registry.default_engines()
    monkeypatch.setattr(registry, "load_engines", lambda: engines)

    def _boom(q, count, timeout):
        raise EngineFailure("bing", "HTTP 503 爆炸", status=503)

    def _tav(q, count, timeout):
        raise EngineFailure("tavily", "无搜索结果")

    monkeypatch.setattr(base, "our_engines", lambda: {"bing": _boom, "tavily": _tav})
    payload = json.loads(web_search._do_web_search("hello"))
    assert payload["type"] == "web_search_error"
    providers = {f["provider"] for f in payload.get("failed", [])}
    assert providers == {"bing", "tavily"}


# ---------- 引擎实现 ----------


def test_tavily_compatible_search_uses_engine_config(monkeypatch) -> None:
    """api 引擎：URL = base_url + /search，key 从 secrets 读取并写进 body。"""
    engine = registry.SearchEngine(
        id="user-demo",
        kind="api",
        base_url="https://search.example/v1",
    )
    monkeypatch.setattr("aris.behavior.search.engines.secret", lambda *parts: "secret")
    calls: list[dict] = []

    def _fake_request(method, url, **kwargs):
        calls.append({"url": url, "kwargs": kwargs})
        return _Resp(
            json.dumps({"results": [{"title": "T", "url": "https://a", "content": "摘要"}]})
        )

    monkeypatch.setattr("aris.behavior.search.engines.bus_core_http_request", _fake_request)
    results = tavily_compatible_search(engine, "q", count=3, timeout=5.0)

    assert calls[0]["url"] == "https://search.example/v1/search"
    payload = json.loads(calls[0]["kwargs"]["body"])
    assert payload["api_key"] == "secret" and payload["max_results"] == 3
    assert results[0].url == "https://a" and results[0].content == "摘要"


def test_tavily_compatible_keyless(monkeypatch) -> None:
    """没有 key 时声明 keyless 头（内置 Tavily 的免费通道）。"""
    engine = registry.SearchEngine(id="tavily", kind="api", base_url="https://api.tavily.com")
    monkeypatch.setattr("aris.behavior.search.engines.secret", lambda *parts: None)
    captured: dict = {}

    def _fake_request(method, url, **kwargs):
        captured.update(kwargs)
        return _Resp(json.dumps({"results": [{"title": "T", "url": "https://a"}]}))

    monkeypatch.setattr("aris.behavior.search.engines.bus_core_http_request", _fake_request)
    tavily_compatible_search(engine, "q", count=1, timeout=5.0)
    assert captured["headers"]["X-Tavily-Access-Mode"] == "keyless"


def test_mcp_search_parses_markdown(monkeypatch) -> None:
    """mcp.call_tool 返回 markdown → 解析成 Result 列表（标题 / 链接 / 摘要）。"""
    engine = registry.SearchEngine(id="exa", kind="mcp", server="exa", tool="web_search_exa")

    def _fake_call_tool(server, tool, args):
        assert (server, tool) == ("exa", "web_search_exa")
        assert args["query"] == "量子计算"
        return (
            "1. [量子计算的进展](https://exa.example/a) — 量子比特数 ascending!\n"
            "2. [Next](https://exa.example/b) – 后续摘要"
        )

    monkeypatch.setattr("aris.behavior.search.engines.bus_behavior_mcp_call_tool", _fake_call_tool)
    results = mcp_search(engine, "量子计算", count=2, timeout=1.0)

    assert [r.url for r in results] == ["https://exa.example/a", "https://exa.example/b"]
    assert results[0].title == "量子计算的进展"
    assert "ascending" in results[0].content


def test_mcp_search_without_links_degrades_to_one_result(monkeypatch) -> None:
    """回包没有链接（全文本）→ 整块当一条无 url 的 Result（web_open 点不了）。"""
    engine = registry.SearchEngine(id="exa", kind="mcp", server="exa", tool="t")
    monkeypatch.setattr(
        "aris.behavior.search.engines.bus_behavior_mcp_call_tool",
        lambda *a, **k: "纯文本摘要：没有 markdown 链接结构的输出。",
    )
    results = mcp_search(engine, "q", count=1, timeout=1.0)

    assert len(results) == 1
    assert results[0].url == ""
    assert "纯文本摘要" in results[0].content


def test_engine_failure_carries_provider() -> None:
    """失败元数据：provider 必带；retry-after 可选挂载。"""
    exc = EngineFailure("bing", "HTTP 429", status=429).with_retry_after("120")
    assert exc.provider == "bing"
    assert exc.retry_after == "120"


def test_render_records_only_openable() -> None:
    """渲染：有 url 收档 RECENT_RESULTS；无链接条目不收档。"""
    try:
        RECENT_RESULTS.clear()
        markdown = render_results(
            [
                Result(url="https://a", title="A", content="摘要A", published="2026-01-01"),
                Result(title="无链接", content="纯文本"),
                Result(url="https://b", title=""),
            ]
        )
        assert "1. [A](https://a)" in markdown
        assert "（发布时间：2026-01-01）" in markdown
        assert "3. [https://b](https://b)" in markdown
        assert set(RECENT_RESULTS) == {1, 3}
        assert RECENT_RESULTS[1]["url"] == "https://a"
    finally:
        RECENT_RESULTS.clear()


class _Resp:
    """最小 HTTP 响应对象（引擎只读 status / text / headers）。"""

    def __init__(self, text: str, status: int = 200) -> None:
        self.text = text
        self.status = status
        self.headers: dict[str, str] = {}
