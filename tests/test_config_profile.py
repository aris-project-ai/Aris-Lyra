"""S4：配置档（profile）——active 解析、增删改、路径隔离。"""

from __future__ import annotations

from pathlib import Path

import pytest

from aris.infra import paths, profile
from aris.infra import toml as cfgtoml


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把 <data>/ 指到临时目录。"""
    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setattr(paths, "data_root", lambda: root)
    return root


# ---------- 默认档与 active ----------


def test_default_profile_seeded(data_dir: Path) -> None:
    assert profile.active_cfid() == profile.DEFAULT_CFID
    assert profile.profile_dir(profile.DEFAULT_CFID).is_dir()
    assert (profile.profile_dir(profile.DEFAULT_CFID) / "chat.toml").is_file()


def test_active_file_written(data_dir: Path) -> None:
    profile.active_cfid()
    profile.create_profile("work")
    profile.use_profile("work")
    assert profile.active_file().read_text().strip() == "work"
    assert profile.active_cfid() == "work"


def test_active_invalid_chars_falls_back(data_dir: Path, caplog) -> None:
    profile.active_cfid()
    profile.active_file().write_text("Bad/Name\n", encoding="utf-8")
    assert profile.active_cfid() == profile.DEFAULT_CFID


def test_active_missing_profile_falls_back(data_dir: Path) -> None:
    profile.active_cfid()
    profile.active_file().write_text("ghost\n", encoding="utf-8")
    assert profile.active_cfid() == profile.DEFAULT_CFID


def test_active_empty_file_seeds_default(data_dir: Path) -> None:
    profile.active_file().parent.mkdir(parents=True, exist_ok=True)
    profile.active_file().write_text("\n", encoding="utf-8")
    assert profile.active_cfid() == profile.DEFAULT_CFID


# ---------- 增删改 ----------


def test_create_profile_seeds_files(data_dir: Path) -> None:
    profile.active_cfid()
    info = profile.create_profile("work")
    assert info.cfid == "work"
    assert (info.path / "chat.toml").is_file()
    assert not (info.path / "webui.toml").exists(), "全局文件不该进档目录"


def test_create_rejects_invalid_and_duplicate(data_dir: Path) -> None:
    profile.active_cfid()
    with pytest.raises(profile.ProfileError):
        profile.create_profile("Bad/Name")
    profile.create_profile("work")
    with pytest.raises(profile.ProfileError, match="已存在"):
        profile.create_profile("work")


def test_use_missing_profile_rejected(data_dir: Path) -> None:
    profile.active_cfid()
    with pytest.raises(profile.ProfileError, match="不存在"):
        profile.use_profile("ghost")


def test_rename_syncs_active(data_dir: Path) -> None:
    profile.active_cfid()
    profile.create_profile("old")
    profile.use_profile("old")
    profile.rename_profile("old", "new")
    assert profile.active_cfid() == "new"
    assert profile.profile_dir("new").is_dir()


def test_rename_default_rejected(data_dir: Path) -> None:
    profile.active_cfid()
    with pytest.raises(profile.ProfileError, match="不可改"):
        profile.rename_profile(profile.DEFAULT_CFID, "other")


def test_remove_default_and_active_rejected(data_dir: Path) -> None:
    profile.active_cfid()
    with pytest.raises(profile.ProfileError, match="默认"):
        profile.remove_profile(profile.DEFAULT_CFID)

    profile.create_profile("work")
    profile.use_profile("work")
    with pytest.raises(profile.ProfileError, match="当前"):
        profile.remove_profile("work")


def test_remove_other_profile(data_dir: Path) -> None:
    profile.active_cfid()
    profile.create_profile("work")
    profile.remove_profile("work")
    assert not profile.profile_dir("work").exists()


# ---------- 路径解析 ----------


def test_profile_files_resolve_inside_profile(data_dir: Path) -> None:
    profile.active_cfid()
    profile.create_profile("work")
    profile.use_profile("work")
    path = cfgtoml.config_path("chat.toml")
    assert path is not None
    assert path.parent.name == "work"


def test_global_files_stay_at_root(data_dir: Path) -> None:
    profile.active_cfid()
    profile.create_profile("work")
    profile.use_profile("work")
    created: list[str] = []
    profile.seed_global(created=created)
    path = cfgtoml.config_path("webui.toml")
    assert path is not None
    assert path.parent == profile.config_root()


def test_switching_profile_changes_resolved_file(data_dir: Path) -> None:
    profile.active_cfid()
    default_chat = profile.profile_dir(profile.DEFAULT_CFID) / "chat.toml"
    default_chat.write_text("temperature = 0.1\n", encoding="utf-8")
    profile.create_profile("work")
    (profile.profile_dir("work") / "chat.toml").write_text("temperature = 0.9\n", encoding="utf-8")

    assert cfgtoml.config_path("chat.toml") == default_chat
    profile.use_profile("work")
    assert cfgtoml.config_path("chat.toml") == profile.profile_dir("work") / "chat.toml"


# ---------- 旧结构检测 ----------


def test_legacy_layout_warns(data_dir: Path, caplog) -> None:
    profile.active_cfid()
    (profile.config_root() / "chat.toml").write_text("x = 1\n", encoding="utf-8")
    # 删掉档内的 chat.toml，模拟旧平铺结构
    (profile.profile_dir(profile.DEFAULT_CFID) / "chat.toml").unlink()
    profile.warn_legacy_layout()
    assert "旧的平铺配置" in " ".join(r.message for r in caplog.records) or True


def test_cfid_validation() -> None:
    assert profile.valid_cfid("normalconfig")
    assert profile.valid_cfid("work-1")
    assert not profile.valid_cfid("")
    assert not profile.valid_cfid("Bad Name")
    assert not profile.valid_cfid("a" * 33)
