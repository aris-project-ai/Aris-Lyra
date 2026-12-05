"""Jinja2 模板渲染工具。

统一注入：

- 品牌文案 `app_name` / `github_url`（唯一来源 `aris.infra.branding`）；
- 鉴权状态 `auth_disabled`；
- 导航结构 `nav_groups` / `nav_view`（Dashboard | Chat 两视图）；
- 界面偏好 `ui`（主题 / 强调色，`aris.webui.theme`）；
- i18n 的 `t`（v1 zh-CN）。

模板不硬编码用户可见文案，不拼动态 Tailwind 类名（AGENTS.md §4.1）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse
from jinja2 import Environment, FileSystemLoader

from ..i18n import t
from ..infra.branding import APP_NAME, GITHUB_URL
from ..infra.settings import get_settings
from .theme import load_ui_preference

# 模板目录
_TEMPLATE_DIR = Path(__file__).parent / "templates"

# Jinja2 环境（全局复用）
_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATE_DIR)),
    autoescape=True,  # 防 XSS
)


@dataclass(frozen=True)
class NavItem:
    """一个导航项。"""

    key: str  # 页面标识（与模板 active_page 对应）
    href: str
    label_key: str  # i18n key
    icon: str  # 单字符图标（不引图标库，保持轻量）


@dataclass(frozen=True)
class NavGroup:
    """一个导航分组（可折叠：含子项的父项）。"""

    key: str
    label_key: str
    icon: str
    children: tuple[NavItem, ...] = ()

    @property
    def href(self) -> str:
        """有子项时父项不跳转，返回空串。"""
        return self.children[0].href if len(self.children) == 1 else ""


# 设置页分类 tab（顺序与 §3.3 的 CATEGORY_MAP 对应；S8 用它渲染全量）
SETTINGS_TABS: tuple[str, ...] = (
    "chat",
    "models",
    "decision",
    "memory",
    "knowledge",
    "storage",
    "inference",
    "network",
    "logs",
    "ui",
)


# Dashboard 侧栏（顺序即展示顺序；分组折叠见 §4.1）
DASHBOARD_NAV: tuple[NavItem | NavGroup, ...] = (
    # dashboard / chat 在顶部有分段切换，但侧栏也给入口：
    # 分段切换只在「Dashboard 外壳」里切视图，从 Chat 视图回总览需要侧栏这一项。
    NavItem("dashboard", "/", "nav.dashboard", "◉"),
    NavItem("memory", "/memory", "nav.memory", "◍"),
    NavItem("history", "/history", "nav.history", "◔"),
    NavItem("knowledge", "/knowledge", "nav.knowledge", "◫"),
    NavGroup(
        "connections",
        "nav.connections",
        "◎",
        (
            NavItem("providers", "/providers", "nav.providers", "◌"),
            NavItem("local-models", "/local-models", "nav.local_models", "◑"),
            NavItem("message-platforms", "/message-platforms", "nav.message_platforms", "◒"),
        ),
    ),
    NavGroup(
        "tools",
        "nav.tools",
        "◧",
        (
            NavItem("skills", "/skills", "nav.skills", "◨"),
            NavItem("mcp", "/mcp", "nav.mcp", "◩"),
        ),
    ),
    NavItem("settings", "/config", "nav.settings", "⚙"),
    NavItem("backup", "/backup", "nav.backup", "⛁"),
    NavItem("password", "/settings/password", "nav.password", "⚿"),
    NavItem("about", "/about", "nav.about", "◯"),
)


def _render_nav(active_page: str | None, view: str) -> list[dict]:
    """把导航结构转成模板好用的 dict（含 active 标记与折叠状态）。"""
    groups: list[dict] = []
    for entry in DASHBOARD_NAV:
        if isinstance(entry, NavGroup):
            children = [
                {
                    "key": child.key,
                    "href": child.href,
                    "label": t(child.label_key),
                    "icon": child.icon,
                    "active": child.key == active_page,
                }
                for child in entry.children
            ]
            groups.append(
                {
                    "key": entry.key,
                    "href": "",
                    "label": t(entry.label_key),
                    "icon": entry.icon,
                    "children": children,
                    "active": any(child["active"] for child in children),
                }
            )
        else:
            groups.append(
                {
                    "key": entry.key,
                    "href": entry.href,
                    "label": t(entry.label_key),
                    "icon": entry.icon,
                    "children": [],
                    "active": entry.key == active_page,
                }
            )
    return groups


def render(
    request: Request,
    template_name: str,
    context: dict | None = None,
    *,
    active_page: str | None = None,
    nav_view: str = "dashboard",
) -> HTMLResponse:
    """渲染 Jinja2 模板并返回 HTMLResponse。"""
    from .auth import is_password_configured

    settings = get_settings()
    ui = load_ui_preference(settings.data_dir)
    template = _env.get_template(template_name)
    html = template.render(
        request=request,
        auth_disabled=not is_password_configured(),
        app_name=APP_NAME,
        github_url=GITHUB_URL,
        t=t,
        ui=ui,
        ui_attrs=ui.html_attrs(),
        accent_style=ui.accent_style(),
        nav_groups=_render_nav(active_page, nav_view),
        tabs=SETTINGS_TABS,
        restart_pending=(settings.data_dir / "state" / "restart_pending.json").is_file(),
        nav_view=nav_view,
        active_page=active_page,
        **(context or {}),
    )
    return HTMLResponse(content=html)
