"""S2：WebUI 外壳与样式管线（三段式布局 / 主题 / 产物入库）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aris.webui import theme as ui_theme

STATIC = Path(__file__).resolve().parents[1] / "src" / "aris" / "webui" / "static"
TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "aris" / "webui" / "templates"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """登录态客户端；data_dir 落到 tmp，ui.json 不污染真实 <data>。"""
    monkeypatch.setenv("ARIS_WEBUI_PASSWORD", "test-pass")
    from aris.webui import rate_limit

    monkeypatch.setattr(rate_limit.login_limiter, "_attempts", {})

    from aris.infra.settings import get_settings

    settings = get_settings()
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "data_dir", data)

    import aris.infra.toml as cfgtoml

    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cfgtoml, "config_dir", lambda: cfg)

    from fastapi.testclient import TestClient

    from aris.webui import create_app

    with TestClient(create_app(), follow_redirects=False) as c:
        c.post("/login", data={"password": "test-pass"})
        yield c


# ---------- 构建产物入库 ----------


def test_built_assets_are_committed() -> None:
    """产物必须入库：uv sync 完不装 Node 也能跑。"""
    for name in ("app.css", "alpine.js"):
        path = STATIC / name
        assert path.is_file(), f"{name} 未入库（跑 scripts/build-web.sh）"
        assert path.stat().st_size > 10_000, f"{name} 太小，可能构建失败"


def test_app_css_has_our_themes_and_components() -> None:
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert "tailwindcss" in css  # 头部构建来源
    assert "aris-light" in css and "aris-dark" in css
    assert ".rail-item" in css and ".setting-card" in css


def test_no_dynamic_class_names_in_templates() -> None:
    """模板不允许把插值拼进类名（`text-{{ x }}` 这类 Tailwind 扫不到）。

    允许 `{{ 'a' if cond }}` 这种「整词选择」：候选类名在模板里是字面量，
    Tailwind 能扫到；禁止的是 `text-{{ x }}` 这种把变量接在前缀后面。
    """
    import re

    # 类名片段后紧跟插值：text-{{ ... }} / bg-{{ ... }}
    pattern = re.compile(r'class="[^"]*(?:[A-Za-z0-9_-])\{\{')
    offenders = [
        f"{path.name}:{line.strip()[:80]}"
        for path in TEMPLATES.rglob("*.html")
        for line in path.read_text(encoding="utf-8").splitlines()
        if pattern.search(line)
    ]
    assert not offenders, offenders


# ---------- 外壳 ----------


def test_pages_share_the_shell(client) -> None:
    for path in ("/", "/chat", "/about", "/config", "/audit", "/history", "/skills", "/logs"):
        body = client.get(path).text
        assert "app.css" in body, path
        assert "shell-rail" in body, path
        assert "Dashboard" in body, path


def test_chat_view_swaps_sidebar(client) -> None:
    body = client.get("/chat").text
    assert "No sessions" in body
    assert "角色列表" in body or "Character list" in body


def test_shell_has_segmented_switch(client) -> None:
    body = client.get("/").text
    assert 'href="/chat"' in body
    assert "rail-segmented" in body


# ---------- 主题 ----------


def test_default_theme_is_system_blue(tmp_path: Path) -> None:
    pref = ui_theme.load_ui_preference(tmp_path)
    assert pref.theme == "system"
    assert pref.accent == "blue"
    assert pref.html_attrs() == {"data-accent": "blue"}


def test_save_and_reload_preference(tmp_path: Path) -> None:
    ui_theme.save_ui_preference(tmp_path, theme="dark", accent="purple")
    pref = ui_theme.load_ui_preference(tmp_path)
    assert pref.theme == "dark"
    assert pref.accent == "purple"
    assert pref.html_attrs()["data-theme"] == "aris-dark"
    assert json.loads((tmp_path / "state" / "ui.json").read_text())["theme"] == "dark"


def test_invalid_values_fall_back(tmp_path: Path) -> None:
    pref = ui_theme.save_ui_preference(
        tmp_path, theme="neon", accent="chartreuse", accent_custom="javascript:alert(1)"
    )
    assert pref.theme == "system"
    assert pref.accent == "blue"
    assert pref.accent_custom == ""


def test_custom_accent_requires_hex(tmp_path: Path) -> None:
    pref = ui_theme.save_ui_preference(tmp_path, accent="custom", accent_custom="#ff00aa")
    assert pref.accent == "custom"
    assert pref.accent_custom == "#ff00aa"
    assert "--accent-custom" in pref.accent_style()


def test_theme_route_writes_and_redirects(client) -> None:
    r = client.post(
        "/ui/theme",
        data={"theme": "dark", "accent": "green", "next_path": "/config"},
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/config"
    body = client.get("/config").text
    assert 'data-theme="aris-dark"' in body
    assert 'data-accent="green"' in body


def test_theme_route_rejects_open_redirect(client) -> None:
    r = client.post("/ui/theme", data={"theme": "dark", "next_path": "//evil.example.com"})
    assert r.headers["location"] == "/"


# ---------- 登录页 ----------


def test_login_page_uses_new_pipeline(client) -> None:
    client.get("/logout")
    body = client.get("/login").text
    assert "app.css" in body
    assert "uno.js" not in body
