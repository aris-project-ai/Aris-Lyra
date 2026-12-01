"""GitHub 下载加速（一个地址，直接拼前缀）。

守的是**边界**：只改写下载类链接，绝不动 API / 网页 / 登录页。
"""

from __future__ import annotations

import pytest

from aris.infra import mirrors


def test_empty_proxy_leaves_url_untouched() -> None:
    url = "https://github.com/a/b/releases/download/v1/x.whl"
    assert mirrors.rewrite_url(url, "") == url
    assert mirrors.rewrite_url(url, "   ") == url


def test_proxy_prefixes_download_url() -> None:
    url = "https://github.com/a/b/releases/download/v1/x.whl"
    assert mirrors.rewrite_url(url, "https://v6.gh-proxy.com") == f"https://v6.gh-proxy.com/{url}"
    # 尾斜杠不重复拼
    assert mirrors.rewrite_url(url, "https://v6.gh-proxy.com/") == f"https://v6.gh-proxy.com/{url}"


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/a/b/releases/download/v1/x.whl",
        "https://github.com/a/b/archive/refs/tags/v1.tar.gz",
        "https://raw.githubusercontent.com/a/b/main/f.txt",
    ],
)
def test_download_urls_recognised(url: str) -> None:
    assert mirrors.is_download_url(url) is True
    assert mirrors.rewrite_url(url, "https://p.example").startswith("https://p.example/")


@pytest.mark.parametrize(
    "url",
    [
        "https://api.github.com/repos/a/b",
        "https://github.com/login",
        "https://github.com/a/b",
        "https://github.com/a/b/issues/1",
        "https://pypi.org/simple/x/",
        "https://modelscope.cn/models/a/b",
    ],
)
def test_non_download_urls_never_rewritten(url: str) -> None:
    """API / 网页 / 登录页一律不改写——把请求交给第三方代理是安全问题。"""
    assert mirrors.is_download_url(url) is False
    assert mirrors.rewrite_url(url, "https://p.example") == url


def test_proxy_must_be_http() -> None:
    url = "https://github.com/a/b/releases/download/v1/x.whl"
    with pytest.raises(mirrors.ProxyError):
        mirrors.rewrite_url(url, "ftp://p.example")


def test_get_proxy_reads_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "aris.infra.toml.load_config",
        lambda instance, _name: type(instance)(github_proxy="https://p.example"),
    )
    mirrors.get_proxy.cache_clear()
    try:
        assert mirrors.get_proxy() == "https://p.example"
    finally:
        mirrors.get_proxy.cache_clear()


def test_invalid_proxy_degrades_to_direct(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "aris.infra.toml.load_config",
        lambda instance, _name: type(instance)(github_proxy="not-a-url"),
    )
    mirrors.get_proxy.cache_clear()
    try:
        assert mirrors.get_proxy() == ""
    finally:
        mirrors.get_proxy.cache_clear()
