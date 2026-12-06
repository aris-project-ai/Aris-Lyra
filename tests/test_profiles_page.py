"""配置管理页（S4 能力的 WebUI 侧）：列表 / 新建 / 切换 / 重命名 / 删除 / 非法名。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> TestClient:
    from aris.infra import paths
    from aris.infra import toml as cfgtoml
    from aris.serve import assemble
    from aris.webui import create_app

    cfg_dir = tmp_path / "config"  # type: ignore[operator]
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "config_dir", lambda: cfg_dir)
    monkeypatch.setattr(cfgtoml, "config_dir", lambda: cfg_dir)
    from aris.infra import settings as settings_module

    monkeypatch.setattr(settings_module.get_settings(), "data_dir", tmp_path)
    assemble()
    return TestClient(create_app())


def test_profiles_page_renders(client: TestClient) -> None:
    r = client.get("/settings/profiles")
    assert r.status_code == 200


def test_create_profile(client: TestClient) -> None:
    from aris.infra import profile

    r = client.post("/settings/profiles/new", data={"cfid": "work"}, follow_redirects=False)
    assert r.status_code == 303 and "saved=1" in r.headers["location"]
    assert "work" in [p.cfid for p in profile.list_profiles()]


def test_switch_profile(client: TestClient) -> None:
    from aris.infra import profile

    client.post("/settings/profiles/new", data={"cfid": "work"})
    r = client.post("/settings/profiles/use", data={"cfid": "work"}, follow_redirects=False)
    assert r.status_code == 303
    assert profile.active_cfid() == "work"


def test_invalid_cfid_rejected(client: TestClient) -> None:
    r = client.post("/settings/profiles/new", data={"cfid": "Bad/Name"}, follow_redirects=False)
    assert "error=invalid_cfid" in r.headers["location"]


def test_remove_active_rejected(client: TestClient) -> None:
    from aris.infra import profile

    active = profile.active_cfid()
    r = client.post("/settings/profiles/remove", data={"cfid": active}, follow_redirects=False)
    assert "error=remove_failed" in r.headers["location"]
    assert active in [p.cfid for p in profile.list_profiles()]
