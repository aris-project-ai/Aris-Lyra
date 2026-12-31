"""S11.1 T1：技能 zip 导入校验、限额、原子落盘与双根发现。"""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path

import pytest

from aris.behavior.skills.conf import ImportLimits
from aris.behavior.skills.import_zip import SkillImportError, import_skill_zip
from aris.behavior.skills.manager import skills_list

SKILL_MD = "---\nname: demo\ndescription: 演示技能\n---\n\n# demo\n"


def _make_zip(path: Path, entries: dict[str, bytes | str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return path


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path]:
    builtin = tmp_path / "builtin"
    user = tmp_path / "user"
    builtin.mkdir()
    user.mkdir()
    return builtin, user


def _run(zip_path: Path, builtin: Path, user: Path, **kw) -> str:
    return import_skill_zip(zip_path, user, builtin_dir=builtin, **kw)


@pytest.mark.parametrize(
    "entries",
    [
        {"SKILL.md": SKILL_MD},
        {"demo/SKILL.md": SKILL_MD, "demo/references/a.md": "ref"},
    ],
)
def test_valid_layouts(roots, tmp_path: Path, entries: dict) -> None:
    """两种合法布局都能原子落盘，返回技能名。"""
    builtin, user = roots
    zip_path = _make_zip(tmp_path / "ok.zip", entries)
    assert _run(zip_path, builtin, user) == "demo"
    assert (user / "demo" / "SKILL.md").is_file()
    assert not list(user.glob(".tmp-*"))


@pytest.mark.parametrize(
    "entries,marker",
    [
        ({"demo/SKILL.md": SKILL_MD, "other/SKILL.md": SKILL_MD}, "SKILL.md"),
        ({"a/b/SKILL.md": SKILL_MD}, "只接受根目录"),
        ({"demo/SKILL.md": SKILL_MD.replace("name: demo", "name: other")}, "不一致"),
        ({"demo/SKILL.md": "# no frontmatter"}, "frontmatter"),
        ({"demo/SKILL.md": SKILL_MD, "demo/run.sh": "x"}, "不支持的文件类型"),
        ({"demo/SKILL.md": SKILL_MD, "demo/.hidden": "x"}, "不安全路径"),
        ({"demo/SKILL.md": SKILL_MD, "demo/../evil.md": "x"}, "不安全路径"),
        ({"demo/SKILL.md": SKILL_MD, "demo/a.pyc": "x"}, "不支持的文件类型"),
    ],
)
def test_invalid_zips_rejected(roots, tmp_path: Path, entries: dict, marker: str) -> None:
    """非法包整体失败且不落盘。"""
    builtin, user = roots
    zip_path = _make_zip(tmp_path / "bad.zip", entries)
    with pytest.raises(SkillImportError, match=marker):
        _run(zip_path, builtin, user)
    assert not (user / "demo").exists()
    assert not list(user.glob(".tmp-*"))


def test_symlink_rejected(roots, tmp_path: Path) -> None:
    """符号链接一律拒绝（防止越出技能目录）。"""
    builtin, user = roots
    zip_path = tmp_path / "sym.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("demo/SKILL.md", SKILL_MD)
        info = zipfile.ZipInfo("demo/link.md")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(SkillImportError, match="符号链接"):
        _run(zip_path, builtin, user)


def test_limits_checked_after_decompression(roots, tmp_path: Path) -> None:
    """限额按解压后计算，单文件 / 总量 / 条目均受控。"""
    builtin, user = roots
    small = ImportLimits(max_total_mb=3, max_entries=10, max_file_mb=1)
    zip_path = _make_zip(
        tmp_path / "big.zip",
        {"demo/SKILL.md": SKILL_MD, "demo/big.md": "x" * (1024 * 1024 + 1)},
    )
    with pytest.raises(SkillImportError, match="单文件"):
        _run(zip_path, builtin, user, limits=small)
    assert not (user / "demo").exists()


def test_name_conflict_builtin_and_user(roots, tmp_path: Path) -> None:
    """同名不覆盖：内置与用户目录都拒绝。"""
    builtin, user = roots
    zip_path = _make_zip(tmp_path / "ok.zip", {"demo/SKILL.md": SKILL_MD})
    (builtin / "demo").mkdir()
    (builtin / "demo" / "SKILL.md").write_text("# builtin", encoding="utf-8")
    with pytest.raises(SkillImportError, match="已存在"):
        _run(zip_path, builtin, user)
    import shutil

    shutil.rmtree(builtin / "demo")
    assert _run(zip_path, builtin, user) == "demo"
    with pytest.raises(SkillImportError, match="已存在"):
        _run(zip_path, builtin, user)


def test_dual_root_list_prefers_builtin(roots, monkeypatch: pytest.MonkeyPatch) -> None:
    """发现顺序内置先、用户后；同名内置优先。"""
    builtin, user = roots
    (builtin / "note").mkdir()
    (builtin / "note" / "SKILL.md").write_text("# note\n\nbuiltin", encoding="utf-8")
    (user / "note").mkdir()
    (user / "note" / "SKILL.md").write_text("# note\n\nuser", encoding="utf-8")
    (user / "custom").mkdir()
    (user / "custom" / "SKILL.md").write_text("# custom\n\nuser only", encoding="utf-8")
    monkeypatch.setattr("aris.behavior.skills.manager.SKILLS_DIR", builtin)
    monkeypatch.setattr("aris.behavior.skills.manager.user_skills_dir", lambda: user)
    items = skills_list()
    assert {i["name"] for i in items} == {"note", "custom"}
    note = next(i for i in items if i["name"] == "note")
    assert note["description"] == "builtin"
