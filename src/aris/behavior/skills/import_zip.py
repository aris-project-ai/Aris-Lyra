"""技能 zip 导入：校验、解压后限额与原子落盘（§4.14）。

只认两种结构：根目录直接是 SKILL.md，或单一顶层目录 <name>/SKILL.md。
导入一个技能等于允许它的 tools.py 在进程内运行（v1 无沙箱），CLI 必须显式确认。
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import uuid
import zipfile
from pathlib import Path

from .conf import ImportLimits, load_import_limits
from .frontmatter import read_skill_meta

ALLOWED_SUFFIXES = frozenset({".md", ".txt", ".py", ".json", ".toml", ".yaml", ".yml", ".csv"})
SKILL_MD = "SKILL.md"


class SkillImportError(RuntimeError):
    """导入失败（携带可直接展示给用户的原因）。"""


def _parts_of(name: str) -> tuple[str, ...]:
    """归一化 zip 内路径并拒绝绝对路径 / .. / 隐藏文件。"""
    clean = name.replace("\\", "/").rstrip("/")
    if not clean:
        return ()
    parts = tuple(clean.split("/"))
    for part in parts:
        if part in ("", ".", "..") or part.startswith(".") or ":" in part:
            raise SkillImportError(f"拒绝不安全路径：{name}")
    return parts


def _check_entry(info: zipfile.ZipInfo, limits: ImportLimits) -> None:
    """逐条校验单条目（符号链接 / 加密 / 扩展名 / 解压后大小）。"""
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        raise SkillImportError(f"拒绝符号链接：{info.filename}")
    if info.flag_bits & 0x1:
        raise SkillImportError(f"拒绝加密条目：{info.filename}")
    parts = _parts_of(info.filename)
    if not parts:
        return
    leaf = parts[-1]
    if info.is_dir():
        return
    if Path(leaf).suffix.lower() not in ALLOWED_SUFFIXES:
        raise SkillImportError(f"不支持的文件类型：{info.filename}")
    if info.file_size > limits.max_file_mb * 1024 * 1024:
        raise SkillImportError(f"单文件解压后超过 {limits.max_file_mb} MB：{info.filename}")


def _layout(infos: list[zipfile.ZipInfo]) -> tuple[str, tuple[str, ...]]:
    """识别两种合法布局，返回 (技能名, 需要写入的相对路径前缀)。"""
    files = [i for i in infos if not i.is_dir()]
    skill_mds = [i for i in files if _parts_of(i.filename)[-1] == SKILL_MD]
    if len(skill_mds) != 1:
        raise SkillImportError("zip 必须且只能包含一个 SKILL.md（不做批量导入）")
    parts = _parts_of(skill_mds[0].filename)
    if len(parts) == 1:
        return "", ()
    if len(parts) != 2:
        raise SkillImportError("只接受根目录 SKILL.md 或单一顶层目录 <name>/SKILL.md")
    name = parts[0]
    for info in infos:
        entry_parts = _parts_of(info.filename)
        if not entry_parts or entry_parts[0] != name:
            raise SkillImportError("拒绝多顶层目录 / 两层以上嵌套的 zip")
        if len(entry_parts) > 2:
            if entry_parts[1] == "references" and len(entry_parts) <= 4:
                continue
            raise SkillImportError(f"拒绝过深嵌套：{info.filename}")
    return name, (name,)


def import_skill_zip(
    zip_path: Path | str,
    user_dir: Path,
    *,
    builtin_dir: Path,
    limits: ImportLimits | None = None,
) -> str:
    """校验并原子导入一个技能 zip，返回技能名；任一步失败不留半成品。"""
    limits = limits or load_import_limits()
    path = Path(zip_path)
    if not path.is_file():
        raise SkillImportError(f"zip 文件不存在：{path}")
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if len(infos) > limits.max_entries:
                raise SkillImportError(f"条目数超过 {limits.max_entries}")
            total = sum(i.file_size for i in infos)
            if total > limits.max_total_mb * 1024 * 1024:
                raise SkillImportError(f"解压后总量超过 {limits.max_total_mb} MB")
            for info in infos:
                _check_entry(info, limits)
            name, prefix = _layout(infos)
            with zf.open(
                next(i for i in infos if not i.is_dir() and _parts_of(i.filename)[-1] == SKILL_MD)
            ) as f:
                meta = read_skill_meta(f.read().decode("utf-8", "replace"))
            if not meta.name or not meta.description:
                raise SkillImportError("SKILL.md 的 frontmatter 必须有非空 name 与 description")
            if name and meta.name != name:
                raise SkillImportError(f"SKILL.md 的 name {meta.name!r} 与顶层目录 {name!r} 不一致")
            if not name:
                name = meta.name
            if not re.fullmatch(r"[a-z0-9-]+", name):
                raise SkillImportError(f"技能名非法（仅允许小写字母/数字/连字符）：{name}")
            if (builtin_dir / name).exists() or (user_dir / name).exists():
                raise SkillImportError(f"技能 {name} 已存在（同名不覆盖；要更新先删再导）")
            user_dir.mkdir(parents=True, exist_ok=True)
            tmp = user_dir / (".tmp-" + uuid.uuid4().hex)
            try:
                tmp.mkdir()
                for info in infos:
                    if info.is_dir():
                        continue
                    parts = _parts_of(info.filename)
                    rel = Path(*parts[len(prefix) :])
                    dest = tmp / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, dest.open("wb") as out:
                        shutil.copyfileobj(src, out)
                os.replace(tmp, user_dir / name)
            except Exception:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
    except zipfile.BadZipFile as exc:
        raise SkillImportError(f"不是合法的 zip：{exc}") from exc
    return name


__all__ = ["ALLOWED_SUFFIXES", "SkillImportError", "import_skill_zip"]
