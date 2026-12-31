"""conda-forge 镜像：默认国内镜像，可按 network.toml 覆盖，非法回落官方。"""

from __future__ import annotations

import pytest

from aris.infra import mirrors
from aris.store import bootstrap


@pytest.fixture
def _clear_cache():
    mirrors.conda_channel.cache_clear()
    yield
    mirrors.conda_channel.cache_clear()


def test_conda_channel_defaults_to_ustc(_clear_cache: None) -> None:
    assert mirrors.conda_channel() == mirrors.DEFAULT_CONDA_FORGE_MIRROR


def test_conda_channel_reads_config(monkeypatch: pytest.MonkeyPatch, _clear_cache: None) -> None:
    monkeypatch.setattr(
        "aris.infra.toml.load_config",
        lambda instance, _name: type(instance)(
            conda_forge_mirror="https://mirror.example/conda-forge/"
        ),
    )
    assert mirrors.conda_channel() == "https://mirror.example/conda-forge"


def test_conda_channel_invalid_or_empty_falls_back_official(
    monkeypatch: pytest.MonkeyPatch, _clear_cache: None
) -> None:
    for value in ("", "not-a-url"):
        monkeypatch.setattr(
            "aris.infra.toml.load_config",
            lambda instance, _name, v=value: type(instance)(conda_forge_mirror=v),
        )
        mirrors.conda_channel.cache_clear()
        assert mirrors.conda_channel() == mirrors.DEFAULT_CONDA_CHANNEL


def test_conda_install_passes_mirror_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path
    from types import SimpleNamespace

    monkeypatch.setattr(bootstrap, "conda_channel", lambda: "https://mirror.example/conda-forge")
    calls: list[list[str]] = []
    monkeypatch.setattr(bootstrap, "_run", lambda cmd, **kw: calls.append(cmd) or "")
    env = SimpleNamespace(prefix=Path("/tmp/pg"), tool_env=lambda: {})
    bootstrap._conda_install(env, Path("/tmp/micromamba"), packages=["postgresql=19"])
    assert calls[0][calls[0].index("-c") + 1] == "https://mirror.example/conda-forge"
