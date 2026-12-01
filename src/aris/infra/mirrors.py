"""GitHub 下载加速：URL 前缀镜像（全局，可开关、可选源、可自加）。

为什么需要：GitHub Releases 在国内常连不上（实测本机直连超时，`v6.gh-proxy.com`
1.8 s 通）。受影响的不只模型——`micromamba`、llama.cpp 的预编译 wheel 都挂在
GitHub Releases 上，装不上就整条链路断掉。

**做法**（对齐 AstrBot 的「URL-prefix mirror」思路，但更严）：

- 镜像值是**模板**，`{url}` 会替换成原始 GitHub 地址；
- **只改写下载类 URL**（releases/download、raw、archive），**不动** `api.github.com`、
  网页、登录页——按域名前缀宽匹配会把不该代理的请求也送进第三方，那是安全边界问题；
- 默认**直连**；不选镜像就完全不变，不改变任何既有行为；
- 用户可**自行添加**镜像名，列表进配置，不在代码里写死。

> 镜像只换**下载地址**：校验值（sha256）永远来自 `infra/components.py`，镜像必须字节一致。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

# 模板占位符：镜像值里的 `{url}` 会被替换成完整原始地址
URL_PLACEHOLDER = "{url}"

# 「直连」的保留名：拼写错误不该静默落到某个镜像上
DIRECT = "direct"

# **下载类** URL 白名单（改写只在这里发生）；故意写死路径而不是「域名包含 github」
_DOWNLOAD_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Releases 附件：github.com/<owner>/<repo>/releases/download/<tag>/<file>
    re.compile(r"^https?://github\.com/[^/]+/[^/]+/releases/download/"),
    # 源码归档：github.com/<owner>/<repo>/archive/refs/...
    re.compile(r"^https?://github\.com/[^/]+/[^/]+/archive/"),
    # 原始文件（脚本 / 配置）
    re.compile(r"^https?://raw\.githubusercontent\.com/"),
)


class MirrorError(RuntimeError):
    """镜像配置非法（未知名字 / 模板缺占位符 / 非 http(s)）。"""


@dataclass
class GitHubMirrorConfig:
    """GitHub 加速配置（`<data>/config/network.toml` 的 `[github]`）。

    **全局档**：换机器 / 换网络环境才变，与角色配置无关（`infra/profile.py` 的
    `GLOBAL_FILES`）。
    """

    # 当前选中的镜像名；`direct` = 不改写（默认）
    mirror: str = DIRECT
    # 镜像名 → 模板（含 `{url}`）。用户可自加，代码不预置任何第三方源。
    mirrors: dict[str, str] = field(default_factory=dict)


def is_download_url(url: str) -> bool:
    """该 URL 是否属于「GitHub 下载」类别（只有这类才允许改写）。"""
    return any(pattern.match(url) for pattern in _DOWNLOAD_PATTERNS)


def validate_template(name: str, template: str) -> str:
    """校验一条镜像模板，返回规范化后的值。

    要求：http(s)、含 `{url}` 占位符。**如果镜像只是纯前缀**（`https://x/`），
    调用方可以写 `https://x/{url}`——模板形式统一，避免两种语法并存。
    """
    value = template.strip()
    if not value:
        raise MirrorError(f"镜像 {name!r} 的地址不能为空")
    if not value.startswith(("http://", "https://")):
        raise MirrorError(f"镜像 {name!r} 必须以 http:// 或 https:// 开头：{value!r}")
    if URL_PLACEHOLDER not in value:
        raise MirrorError(
            f"镜像 {name!r} 缺少 {URL_PLACEHOLDER} 占位符：{value!r}",
        )
    return value


def rewrite_url(
    url: str,
    config: GitHubMirrorConfig | None = None,
    *,
    mirror: str | None = None,
    mirrors: Mapping[str, str] | None = None,
) -> str:
    """按配置改写下载 URL；不该改写时**原样返回**。

    `mirror` / `mirrors` 显式传入时优先于 `config`（CLI 试跑、测试用）。
    """
    selected = mirror if mirror is not None else (config.mirror if config else DIRECT)
    table = mirrors if mirrors is not None else (config.mirrors if config else {})

    if not selected or selected == DIRECT:
        return url
    if not is_download_url(url):
        return url

    template = table.get(selected)
    if template is None:
        # 未知镜像名不静默降级成直连：用户以为开了加速却还在裸连，最难查
        known = ", ".join(sorted(table)) or "（空）"
        raise MirrorError(f"未知的 GitHub 镜像 {selected!r}（已配置：{known}）")
    return template.replace(URL_PLACEHOLDER, url)


@dataclass
class NetworkConfig:
    """`network.toml` 的原始结构（只用到 `[github]` 表）。"""

    github: dict[str, Any] = field(default_factory=dict)


@lru_cache
def get_github_config() -> GitHubMirrorConfig:
    """加载并校验 `[github]` 表（单例；改配置需重启进程生效，与其他模块配置一致）。

    容错口径：单条镜像模板非法 → **记 warning 并跳过该条**（它是可选项）；
    `mirror` 指向不存在的名字 → 留原样，等真正改写时抛 :class:`MirrorError`，
    不在这里静默降级成直连（用户以为开了加速却没开，最难查）。
    """
    from loguru import logger

    from .toml import load_config

    raw = load_config(NetworkConfig(), "network.toml")
    table = raw.github if isinstance(raw.github, dict) else {}

    mirrors: dict[str, str] = {}
    entries = table.get("mirrors")
    if isinstance(entries, dict):
        for name, template in entries.items():
            if not isinstance(template, str):
                logger.warning(f"GitHub 镜像 {name!r} 不是字符串，已忽略")
                continue
            try:
                mirrors[str(name)] = validate_template(str(name), template)
            except MirrorError as exc:
                logger.warning(f"GitHub 镜像 {name!r} 配置非法，已忽略：{exc}")

    selected = str(table.get("mirror") or DIRECT).strip() or DIRECT
    return GitHubMirrorConfig(mirror=selected, mirrors=mirrors)


def current_download_url(url: str) -> str:
    """按当前配置改写一个下载 URL（调用方的统一入口）。"""
    return rewrite_url(url, get_github_config())


def describe(config: GitHubMirrorConfig) -> list[dict[str, str]]:
    """给 CLI / WebUI 的镜像清单（含「直连」这一项）。"""
    rows = [{"name": DIRECT, "template": "", "selected": config.mirror == DIRECT}]
    rows.extend(
        {
            "name": name,
            "template": config.mirrors[name],
            "selected": config.mirror == name,
        }
        for name in sorted(config.mirrors)
    )
    return rows


__all__ = [
    "DIRECT",
    "URL_PLACEHOLDER",
    "GitHubMirrorConfig",
    "MirrorError",
    "NetworkConfig",
    "current_download_url",
    "describe",
    "get_github_config",
    "is_download_url",
    "rewrite_url",
    "validate_template",
]
