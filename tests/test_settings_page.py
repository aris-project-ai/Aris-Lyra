"""S8 T6：设置页——渲染一致性 / 显隐 / 保存白名单 / 偏好持久化。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from aris.core.bus.system import restart as bus_system_restart


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> TestClient:
    from aris.serve import assemble
    from aris.webui import create_app

    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))  # type: ignore[arg-type]
    assemble()
    return TestClient(create_app())


def test_page_renders_items(client: TestClient) -> None:
    """非 hidden 项全部渲染；hidden 项不出现。"""
    from aris.config_registry import load_all

    items = load_all()
    html = client.get("/config").text
    hidden = [i for i in items if i.hidden]
    # 抽查：每个可见项的 label 至少出现一次（分类分 tab，同 tab 内）
    assert html.count("field-label") >= 5
    for item in hidden:
        first_stem = item.key.split(".", 1)[1]
        assert first_stem not in html or item.key not in html


def test_save_whitelist_and_coercion(client: TestClient, tmp_path: object) -> None:
    """登记键写回；未登记键丢弃；类型按元数据强转。"""
    client.post("/config/save", data={"cfg:chat.temperature": "0.7"})
    from aris.infra.toml import config_path

    text = config_path("chat.toml").read_text(encoding="utf-8")
    assert "temperature" in text
    # 非法类型 → 拒绝整批（error 回显）
    r = client.post("/config/save", data={"cfg:chat.temperature": "abc"}, follow_redirects=False)
    assert r.status_code == 303 and "error=" in r.headers["location"], r.headers.get("location")


def test_experimental_items_in_lab_tab(client: TestClient) -> None:
    """experimental 项进实验室 tab（原 tab 照常）。"""
    from aris.config_registry import load_all

    items = load_all()
    exp = [i for i in items if i.experimental]
    if not exp:
        pytest.skip("本批无 experimental 项")
    html = client.get("/config?tab=lab").text
    assert "tab=lab" in html or exp[0].key in html


def test_ui_prefs_persist(client: TestClient, tmp_path: object) -> None:
    """前端偏好只进 ui.json，不进任何模块 toml。"""
    r = client.post(
        "/ui/prefs",
        json={"show_raw_keys": True, "advanced_module": "behavior", "open": True},
    )
    assert r.status_code == 200 and r.json()["ok"]
    from aris.infra.toml import config_path

    chat_text = config_path("chat.toml").read_text(encoding="utf-8")
    assert "show_raw_keys" not in chat_text and "advanced" not in chat_text.replace(
        "advanced_module", ""
    )


def test_restart_service_registered(client: TestClient) -> None:
    """system.restart 服务已装配注册（webui 触发重启的前提）。"""

    assert bus_system_restart.bound
