"""统一连接页的搜索顺序分类（§4.5）：页面渲染 + 顺序 / 启停 / 删除 / 新建写回。

全部走 TestClient 与真实总线服务（conftest 已 assemble），配置目录落到 tmp；
注册表文件读写在 `<data>/config/search_engines.toml`，通过 patch `paths.config_dir` 隔离。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from aris.webui import rate_limit


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """带登录、配置目录隔离的 webui 测试客户端。"""
    monkeypatch.setenv("ARIS_WEBUI_PASSWORD", "test-pass")
    monkeypatch.setattr(rate_limit.login_limiter, "_attempts", {})

    from aris.infra.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)

    import aris.infra.toml as cfgtoml
    from aris.infra import paths

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cfgtoml, "config_dir", lambda: cfg_dir)
    monkeypatch.setattr(paths, "config_dir", lambda: cfg_dir)

    from fastapi.testclient import TestClient

    from aris.webui import create_app

    with TestClient(create_app(), follow_redirects=False) as c:
        assert c.post("/login", data={"password": "test-pass"}).status_code == 303
        yield c


def _registry_file(tmp_path: Path) -> Path:
    """隔离后的注册表文件路径。"""
    return tmp_path / "config" / "search_engines.toml"


def _engine_ids(path: Path) -> list[str]:
    """读回写盘顺序。"""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return [str(item["id"]) for item in data.get("engines", [])]


def test_connections_page_renders_search_order(client) -> None:
    """默认打开搜索顺序分类：顺序输入框 + auto 固定行 + 三个内置引擎。"""
    r = client.get("/connections")
    assert r.status_code == 200
    assert "搜索顺序" in r.text
    assert 'id="search-order-input"' in r.text
    assert 'value="bing,tavily,exa"' in r.text
    assert 'data-engine-id="bing"' in r.text
    assert 'data-engine-id="exa"' in r.text


def test_reorder_writes_registry(client, tmp_path: Path) -> None:
    """保存顺序按逗号数组写盘，顺序即 fallback 顺序。"""
    r = client.post("/connections/search/order", data={"order": "tavily,bing,exa"})
    assert r.status_code == 303
    assert r.headers["location"] == "/connections?selected=search"
    assert _engine_ids(_registry_file(tmp_path)) == ["tavily", "bing", "exa"]


def test_reorder_rejects_incomplete_order(client, tmp_path: Path) -> None:
    """顺序缺项 / 含未知项：回跳带错误，文件不落盘。"""
    r = client.post("/connections/search/order", data={"order": "bing,tavily"})
    assert r.status_code == 303
    assert "error=" in r.headers["location"]
    assert not _registry_file(tmp_path).exists()


def test_toggle_and_delete(client, tmp_path: Path) -> None:
    """禁用 Bing 可写盘；删除 Bing 被拒；删除 Exa 生效。"""
    assert client.post("/connections/search/toggle", data={"id": "bing"}).status_code == 303
    path = _registry_file(tmp_path)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["engines"][0]["enabled"] is False

    r = client.post("/connections/search/delete", data={"id": "bing"})
    assert r.status_code == 303
    assert "error=" in r.headers["location"]
    assert "bing" in _engine_ids(path)

    assert client.post("/connections/search/delete", data={"id": "exa"}).status_code == 303
    assert _engine_ids(path) == ["bing", "tavily"]


def test_add_engine_appends(client, tmp_path: Path) -> None:
    """新建 Tavily 兼容 api 引擎追加到末尾。"""
    r = client.post(
        "/connections/search/add",
        data={
            "id": "user-demo",
            "kind": "api",
            "base_url": "https://search.example/v1",
            "api_key_env": "DEMO_SEARCH_KEY",
            "server": "",
            "tool": "",
        },
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/connections?selected=search"
    assert _engine_ids(_registry_file(tmp_path))[-1] == "user-demo"


def test_add_engine_rejects_plain_id(client, tmp_path: Path) -> None:
    """用户新建 id 必须以 user- 开头。"""
    r = client.post(
        "/connections/search/add",
        data={"id": "demo", "kind": "api", "base_url": "https://x"},
    )
    assert r.status_code == 303
    assert "error=" in r.headers["location"]
    assert not _registry_file(tmp_path).exists()
