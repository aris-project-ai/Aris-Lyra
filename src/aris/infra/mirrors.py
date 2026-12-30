"""下载镜像：GitHub 下载加速与 conda-forge channel 镜像。

GitHub：配置里填一个加速地址（如 `https://v6.gh-proxy.com`），所有 GitHub
**下载**链接变成 `<加速地址>/<原始链接>`；留空 = 直连，什么都不改。

conda-forge：默认走 USTC 镜像（国内直连 conda.anaconda.org 的 488MB repodata 会卡住），
`network.toml` 可覆盖；留空或非法则回落官方 `conda-forge`。

**只改下载类链接**（`releases/download`、`archive`、`raw`）：`api.github.com` / 网页 /
登录页不改——把那些也塞进第三方代理，是把不该给的东西给出去了。

为什么需要：本机实测直连 GitHub Releases 41.7 s（甚至超时），经加速 3.2 s；
`micromamba` 与 llama.cpp 的预编译 wheel 都挂在那儿，装不上整条链路就断。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from loguru import logger

# 下载类 URL 白名单：只在这里改写
_DOWNLOAD_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^https?://github\.com/[^/]+/[^/]+/releases/download/"),
    re.compile(r"^https?://github\.com/[^/]+/[^/]+/archive/"),
    re.compile(r"^https?://raw\.githubusercontent\.com/"),
)

DEFAULT_CONDA_CHANNEL = "conda-forge"
DEFAULT_CONDA_FORGE_MIRROR = "https://mirrors.ustc.edu.cn/anaconda/cloud/conda-forge"


@dataclass
class _NetworkFile:
    """`network.toml`（全局网络配置）。"""

    github_proxy: str = field(default="")
    conda_forge_mirror: str = field(default=DEFAULT_CONDA_FORGE_MIRROR)


class ProxyError(RuntimeError):
    """加速地址配错了（不是 http(s)）。"""


def is_download_url(url: str) -> bool:
    """是否属于「GitHub 下载」类别。"""
    return any(pattern.match(url) for pattern in _DOWNLOAD_PATTERNS)


def rewrite_url(url: str, proxy: str) -> str:
    """把加速地址拼在下载链接前面；不该改或没配就原样返回。"""
    base = proxy.strip().rstrip("/")
    if not base:
        return url
    if not base.startswith(("http://", "https://")):
        raise ProxyError(f"GitHub 加速地址必须以 http:// 或 https:// 开头：{proxy!r}")
    if not is_download_url(url):
        return url
    return f"{base}/{url}"


@lru_cache
def get_proxy() -> str:
    """当前加速地址（空 = 直连）；改配置后需重启进程生效。"""
    from .toml import load_config

    raw = load_config(_NetworkFile(), "network.toml")
    value = str(raw.github_proxy or "").strip()
    if value and not value.startswith(("http://", "https://")):
        logger.warning(f"GitHub 加速地址非法（需 http(s)），按直连处理：{value!r}")
        return ""
    return value


def current_download_url(url: str) -> str:
    """按当前配置改写下载链接（调用方统一入口）。"""
    return rewrite_url(url, get_proxy())


@lru_cache
def conda_channel() -> str:
    """conda-forge channel 地址（默认国内镜像，留空/非法回落官方）。"""
    from .toml import load_config

    raw = load_config(_NetworkFile(), "network.toml")
    value = str(raw.conda_forge_mirror or "").strip().rstrip("/")
    if not value:
        return DEFAULT_CONDA_CHANNEL
    if not value.startswith(("http://", "https://")):
        logger.warning(f"conda-forge 镜像地址非法（需 http(s)），改用官方 channel：{value!r}")
        return DEFAULT_CONDA_CHANNEL
    return value


__all__ = [
    "DEFAULT_CONDA_CHANNEL",
    "DEFAULT_CONDA_FORGE_MIRROR",
    "ProxyError",
    "conda_channel",
    "current_download_url",
    "get_proxy",
    "is_download_url",
    "rewrite_url",
]
