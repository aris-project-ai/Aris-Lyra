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
    monkeypatch.setattr("aris.webui.auth._legacy_password", lambda: "test-pass")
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


def test_app_css_has_our_tokens_and_components() -> None:
    """产物必须带设计 token 与结构类（UnoCSS 版，S5.5）。"""
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert "UnoCSS" in css or "Source:" in css  # 头部构建来源
    # 深浅色与 6 组强调色都落在 CSS 变量上
    assert "html.dark" in css
    for accent in ("blue", "cyan", "green", "purple", "orange", "pink", "custom"):
        assert f"data-accent='{accent}'" in css, accent
    # 结构类（styles.css）与语义类（shortcuts）都要在
    assert ".rail-item" not in css  # 已改名为 .nav-item
    assert ".nav-item" in css and ".rail-theme-panel" in css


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
        assert 'class="rail"' in body, path
        assert "Dashboard" in body, path


def test_chat_view_swaps_sidebar(client) -> None:
    body = client.get("/chat").text
    assert "No sessions" in body
    assert "角色列表" in body or "Character list" in body


def test_shell_has_segmented_switch(client) -> None:
    body = client.get("/").text
    assert 'href="/chat"' in body
    assert "rail-seg" in body


def test_sidebar_has_dashboard_entry(client) -> None:
    """S5.5：侧栏补上「仪表盘」入口（顶部切换之外的第二条路）。"""
    body = client.get("/history").text
    assert 'href="/"' in body


def test_sidebar_has_no_dead_model_link(client) -> None:
    """S5.5：/models 没有路由，死链已删。"""
    body = client.get("/providers").text
    assert 'href="/models"' not in body


# ---------- 主题 ----------


def test_default_theme_is_system_blue(tmp_path: Path) -> None:
    pref = ui_theme.load_ui_preference(tmp_path)
    assert pref.theme == "system"
    assert pref.accent == "blue"
    assert pref.html_attrs() == {"data-accent": "blue", "data-theme": "system"}


def test_save_and_reload_preference(tmp_path: Path) -> None:
    ui_theme.save_ui_preference(tmp_path, theme="dark", accent="purple")
    pref = ui_theme.load_ui_preference(tmp_path)
    assert pref.theme == "dark"
    assert pref.accent == "purple"
    assert pref.html_attrs()["data-theme"] == "dark"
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
    assert 'data-theme="dark"' in body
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


# ---------- UnoCSS 配置守卫（S5.5） ----------

UNO_CONFIG = Path(__file__).resolve().parents[1] / "webui" / "uno.config.js"

# 这些是 UnoCSS 的变体前缀：以它们开头的 shortcut 名在顶层会被拆成「变体 + 剩余类名」，
# 结果什么都不生成（实测 hover-lift / link-muted / focus-ring 全部静默失效）。
VARIANT_PREFIXES = (
    "hover-",
    "focus-",
    "focus-within-",
    "focus-visible-",
    "active-",
    "visited-",
    "target-",
    "disabled-",
    "checked-",
    "enabled-",
    "dark-",
    "link-",
    "print-",
    "portrait-",
    "rtl-",
    "ltr-",
    "svg-",
    "all-",
    "nth-",
    "children-",
)


def _shortcut_names() -> list[str]:
    """从 uno.config.js 抠出 shortcut 名（配置是纯数据，正则够用，不必跑 Node）。"""
    import re

    text = UNO_CONFIG.read_text(encoding="utf-8")
    start = text.index("  shortcuts: [")
    end = text.index("\n  rules: [", start)
    block = text[start:end]
    return re.findall(r"\[\s*'([a-zA-Z][\w-]*)'", block)


def test_shortcut_names_are_not_hijacked_by_variants() -> None:
    """shortcut 名不能以变体前缀开头，否则顶层引用时静默失效（S5.5 踩过）。"""
    offenders = [name for name in _shortcut_names() if name.startswith(VARIANT_PREFIXES)]
    assert not offenders, f"shortcut 名被变体前缀吞掉：{offenders}"


def test_shortcut_list_is_not_empty() -> None:
    """守卫本身要能读到名字，别正则改坏了还静默通过。"""
    assert len(_shortcut_names()) > 30


def _css_escape(name: str) -> str:
    """按 UnoCSS 的规则转义类名里的特殊字符（冒号、方括号等要加反斜杠）。"""
    return "".join("\\" + ch if not (ch.isalnum() or ch in "-_") else ch for ch in name)


def test_every_template_class_exists_in_built_css() -> None:
    """模板里的类名必须真的生成了 CSS（UnoCSS 是静态扫描，写错名字是静默失效）。"""
    import re

    css = (STATIC / "app.css").read_text(encoding="utf-8")
    missing: dict[str, set[str]] = {}
    for path in TEMPLATES.rglob("*.html"):
        text = path.read_text(encoding="utf-8")
        used: set[str] = set()
        for match in re.finditer('class="([^"]*)"', text):
            # `{{ \'a\' if cond else \'b\' }}` 里的字面量是条件值，先剔掉整段再收分支
            body = re.sub(r"\{\{.*?\}\}", " ", match.group(1))
            for frag in re.findall(r"'([^']*)'", body):
                used.update(frag.split())
            used.update(re.sub(r"\{%.*?%\}", " ", body).split())
        # Alpine 绑定与内联表达式会混进 class 列表，只留像类名的
        unknown = {
            cls
            for cls in used
            if not cls.startswith(("@", "x-", ":", "{")) and "." + _css_escape(cls) not in css
        }
        if unknown:
            missing[path.name] = unknown
    assert not missing, missing


def test_all_nav_links_resolve(client) -> None:
    """侧栏里的每个链接都必须能打开（S5.5：/models 与 /mcp 曾是 404 死链）。"""
    import re

    body = client.get("/providers").text
    hrefs = {
        href
        for href in re.findall('href="(/[^"?#]*)"', body)
        if not href.startswith(("/static", "/logout"))
    }
    assert hrefs, "没抓到导航链接，选择器可能失效"
    for href in sorted(hrefs):
        assert client.get(href).status_code == 200, href
