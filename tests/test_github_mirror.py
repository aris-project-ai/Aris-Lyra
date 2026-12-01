"""S5b：GitHub 下载加速（URL 前缀镜像）。

守的是**安全边界**：只改写下载类地址，绝不动 API / 网页 / 登录页。
按域名宽匹配会把不该代理的请求送进第三方，这是与「鉴权不能前缀宽匹配」同类的坑。
"""

from __future__ import annotations

import pytest

from aris.infra import mirrors


def test_direct_leaves_url_untouched() -> None:
    url = "https://github.com/a/b/releases/download/v1/x.whl"
    assert mirrors.rewrite_url(url, mirror=mirrors.DIRECT, mirrors={}) == url
    # 空选择也当直连
    assert mirrors.rewrite_url(url, mirror="", mirrors={}) == url


def test_prefix_template_applied_to_downloads() -> None:
    url = "https://github.com/a/b/releases/download/v1/x.whl"
    got = mirrors.rewrite_url(url, mirror="p", mirrors={"p": "https://m.example/{url}"})
    assert got == f"https://m.example/{url}"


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
    """API / 网页 / 登录页一律不改写——按域名宽匹配会泄露请求内容给第三方。"""
    assert mirrors.is_download_url(url) is False
    assert mirrors.rewrite_url(url, mirror="p", mirrors={"p": "https://m.example/{url}"}) == url


def test_unknown_mirror_raises_instead_of_silently_direct() -> None:
    """配了不存在的源却静默直连，是最难查的失败：用户以为开了加速。"""
    url = "https://github.com/a/b/releases/download/v1/x.whl"
    with pytest.raises(mirrors.MirrorError):
        mirrors.rewrite_url(url, mirror="nope", mirrors={"p": "https://m.example/{url}"})


def test_template_must_contain_placeholder() -> None:
    with pytest.raises(mirrors.MirrorError):
        mirrors.validate_template("p", "https://m.example/")


def test_template_must_be_http() -> None:
    with pytest.raises(mirrors.MirrorError):
        mirrors.validate_template("p", "ftp://m.example/{url}")
    with pytest.raises(mirrors.MirrorError):
        mirrors.validate_template("p", "")


def test_describe_lists_direct_first() -> None:
    cfg = mirrors.GitHubMirrorConfig(mirror="p", mirrors={"p": "https://m.example/{url}"})
    rows = mirrors.describe(cfg)
    assert rows[0]["name"] == mirrors.DIRECT
    assert rows[1]["name"] == "p"
    assert rows[1]["selected"] is True


def test_bad_entries_skipped_when_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    """单条模板非法 → 只跳过这一条（可选项，不能让整份配置失效）。"""

    def fake_load(instance, _filename):
        instance.github = {
            "mirror": "good",
            "mirrors": {
                "good": "https://m.example/{url}",
                "no_placeholder": "https://bad.example/",
                "not_str": 123,
            },
        }
        return instance

    monkeypatch.setattr("aris.infra.toml.load_config", fake_load)
    mirrors.get_github_config.cache_clear()
    try:
        cfg = mirrors.get_github_config()
    finally:
        mirrors.get_github_config.cache_clear()
    assert set(cfg.mirrors) == {"good"}
    assert cfg.mirror == "good"
