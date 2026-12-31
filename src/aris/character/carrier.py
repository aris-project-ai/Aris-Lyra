"""角色载体:`<data>/characters/<cid>/` 的读写与生命周期(S10 §4.8)。

一个角色 = 一个目录,只有两类文件:

- `prompt.md`     完整人设 / 系统提示词正文(见 `prompt.py`);
- `character.toml` 配置:name / library_id / model / fortnightly_model / thinking / error_text。

**cid 是目录名**,创建后不可改:
`^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$`(允许大写、允许数字开头),拒绝 `.` / `..` 与路径分隔符;
查重**忽略大小写**(`Aris` / `aris` 在 macOS / Windows 会撞成同一个目录)。
不填时自动生成 12 位小写十六进制。

**软删除**:目录移到 `<data>/characters/.trash/<cid>-<时间戳>/`,记忆库保留;
可恢复,也可彻底删除。平台绑定由 `platforms.accounts` 现算,所以删除即自动解绑。
"""

from __future__ import annotations

import builtins
import json
import re
import shutil
import tomllib
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .prompt import (
    CHARACTER_FILE,
    DEFAULT_NAME,
    DEFAULT_PROMPT,
    PROMPT_FILE,
    read_prompt,
    write_prompt,
)

CHARACTERS_DIR = "characters"
TRASH_DIR = ".trash"
# 首次播种标记:删光角色后不再自动复活
SEED_MARKER = "characters.json"

_CID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
# character.toml 里可选的配置键(空值不写)
_OPTIONAL = ("library_id", "model", "fortnightly_model", "thinking", "error_text")


def validate_cid(cid: str) -> str:
    """校验 cid 可安全作为目录名;不合法抛 ValueError。"""
    clean = (cid or "").strip()
    if not _CID.fullmatch(clean) or clean in (".", ".."):
        raise ValueError(f"非法 cid {cid!r}:只允许字母/数字/下划线/连字符,以字母或数字开头,最长 32")
    return clean


def new_cid() -> str:
    """自动生成:12 位小写十六进制(与已有角色同规格)。"""
    return uuid.uuid4().hex[:12]


def _toml_str(value: str) -> str:
    """文本 → TOML 字符串(单行普通串,含换行用多行基本串)。"""
    if "\n" not in value and '"' not in value and "\\" not in value:
        return f'"{value}"'
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"""\n{escaped}\n"""'


def _render_toml(values: dict[str, str]) -> str:
    lines = [
        "# 角色配置(改名 / 改人设不影响 cid;平台绑定由 platforms 配置现算)",
        "",
        f"name = {_toml_str(values.get('name') or DEFAULT_NAME)}",
    ]
    lines += [f"{key} = {_toml_str(values[key])}" for key in _OPTIONAL if values.get(key)]
    return "\n".join(lines) + "\n"


def _optional(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


@dataclass(frozen=True)
class CharacterInfo:
    """列表项:cid + 可读名 + 目录 + 绑定(记忆库 / 模型)。"""

    cid: str
    name: str
    path: Path
    library_id: str | None = None
    model: str | None = None


@dataclass(frozen=True)
class CharacterProfile:
    """一个角色的完整配置 + 人设正文。"""

    cid: str
    name: str
    prompt: str
    library_id: str | None = None
    model: str | None = None
    fortnightly_model: str | None = None
    thinking: str | None = None
    error_text: str | None = None

    def system_prompt(self) -> str:
        """人设正文(工具提示由 behavior 运行期追加)。"""
        return self.prompt.strip()


class CharacterStore:
    """`<data>/characters/` 目录的读写门面。"""

    def __init__(self, root: Path) -> None:
        self.root = root

    # ---------------------------------------------------------------- 路径与查询

    def _dir(self, cid: str) -> Path:
        return self.root / validate_cid(cid)

    def cids(self) -> list[str]:
        """现有角色 cid(跳过 `.trash` 与非目录;按名字排序,稳定可复现)。"""
        if not self.root.is_dir():
            return []
        return sorted(
            path.name
            for path in self.root.iterdir()
            if path.is_dir() and path.name != TRASH_DIR and (path / CHARACTER_FILE).is_file()
        )

    def find(self, cid: str) -> str | None:
        """按 cid 找实际目录名(忽略大小写;找不到返回 None)。"""
        wanted = (cid or "").strip().lower()
        return next((known for known in self.cids() if known.lower() == wanted), None)

    def exists(self, cid: str) -> bool:
        return self.find(cid) is not None

    def load(self, cid: str) -> CharacterProfile:
        """读一个角色;不存在 / 旧格式时抛错并说明。"""
        actual = self.find(cid)
        if actual is None:
            raise FileNotFoundError(self._missing(cid))
        directory = self.root / actual
        with (directory / CHARACTER_FILE).open("rb") as handle:
            data = tomllib.load(handle)
        if not (directory / PROMPT_FILE).is_file():
            raise ValueError(
                f"角色 {actual} 是旧格式(缺 {PROMPT_FILE}):v1.0.0 之前不保证可迁移,请删除或另建角色"
            )
        return CharacterProfile(
            cid=actual,
            name=str(data.get("name") or actual),
            prompt=read_prompt(directory),
            library_id=_optional(data.get("library_id")),
            model=_optional(data.get("model")),
            fortnightly_model=_optional(data.get("fortnightly_model")),
            thinking=_optional(data.get("thinking")),
            error_text=_optional(data.get("error_text")),
        )

    def list(self) -> list[CharacterInfo]:
        """列出角色;坏目录不阻塞列表(名字退化成 cid)。"""
        infos: list[CharacterInfo] = []
        for cid in self.cids():
            try:
                profile = self.load(cid)
                infos.append(
                    CharacterInfo(
                        cid=cid,
                        name=profile.name,
                        path=self.root / cid,
                        library_id=profile.library_id,
                        model=profile.model,
                    )
                )
            except OSError, ValueError, KeyError:
                infos.append(CharacterInfo(cid=cid, name=cid, path=self.root / cid))
        return infos

    def system_prompt(self, cid: str) -> str:
        return self.load(cid).system_prompt()

    def thinking(self, cid: str) -> str | None:
        """该角色的思考档位（None = 不覆盖模型级）。"""
        return self.load(cid).thinking

    def error_text(self, cid: str) -> str | None:
        """该角色的报错文案（None = 回落全局）。"""
        return self.load(cid).error_text

    # ---------------------------------------------------------------- 创建与修改

    def create(
        self,
        *,
        name: str = DEFAULT_NAME,
        cid: str | None = None,
        prompt_text: str | None = None,
        library_id: str | None = None,
        model: str | None = None,
        thinking: str | None = None,
        error_text: str | None = None,
    ) -> CharacterProfile:
        """新建角色(cid 缺省自动生成;大小写不敏感查重)。"""
        chosen = new_cid() if not cid else validate_cid(cid)
        existing = self.find(chosen)
        if existing is not None:
            raise FileExistsError(f"角色已存在:{existing}(cid 不区分大小写)")
        directory = self.root / chosen
        directory.mkdir(parents=True)
        write_prompt(directory, prompt_text or DEFAULT_PROMPT)
        (directory / CHARACTER_FILE).write_text(
            _render_toml(
                {
                    "name": name or DEFAULT_NAME,
                    "library_id": library_id or "",
                    "model": model or "",
                    "thinking": thinking or "",
                    "error_text": error_text or "",
                }
            ),
            "utf-8",
        )
        self._mark_seeded()
        return self.load(chosen)

    def rename(self, cid: str, name: str) -> CharacterProfile:
        """改名:只动 `character.toml` 的 name,目录名不变。"""
        profile = self.load(cid)
        clean = (name or "").strip()
        if not clean:
            raise ValueError("角色名不能为空")
        self._write_config(profile, name=clean)
        return self.load(profile.cid)

    def set_prompt(self, cid: str, text: str) -> CharacterProfile:
        """改人设:只动 `prompt.md`。"""
        profile = self.load(cid)
        write_prompt(self.root / profile.cid, text)
        return self.load(profile.cid)

    def set_library(self, cid: str, library_id: str | None) -> CharacterProfile:
        """改记忆库绑定(空 = 解除)。"""
        profile = self.load(cid)
        self._write_config(profile, library_id=library_id or "")
        return self.load(profile.cid)

    def set_model(self, cid: str, model: str | None) -> CharacterProfile:
        """改角色模型(空 = 用全局默认)。"""
        profile = self.load(cid)
        self._write_config(profile, model=model or "")
        return self.load(profile.cid)

    def set_fortnightly_model(self, cid: str, model: str | None) -> CharacterProfile:
        """改两周记专用模型(空 = 沿解析链往下)。"""
        profile = self.load(cid)
        self._write_config(profile, fortnightly_model=model or "")
        return self.load(profile.cid)

    def _write_config(self, profile: CharacterProfile, **changes: str) -> None:
        values = {
            "name": profile.name,
            "library_id": profile.library_id or "",
            "model": profile.model or "",
            "fortnightly_model": profile.fortnightly_model or "",
            "thinking": profile.thinking or "",
            "error_text": profile.error_text or "",
        }
        values.update(changes)
        (self.root / profile.cid / CHARACTER_FILE).write_text(_render_toml(values), "utf-8")

    # ---------------------------------------------------------------- 删除与恢复

    def soft_delete(self, cid: str) -> Path:
        """软删除:目录移到 `.trash/<cid>-<时间戳>/`,返回新路径。"""
        actual = self.find(cid)
        if actual is None:
            raise FileNotFoundError(self._missing(cid))
        trash = self.root / TRASH_DIR
        trash.mkdir(parents=True, exist_ok=True)
        target = trash / f"{actual}-{datetime.now():%Y%m%d-%H%M%S}"
        (self.root / actual).rename(target)
        return target

    def trash(self) -> builtins.list[dict]:
        """回收站列表(name / cid / 路径),按名字倒序。"""
        directory = self.root / TRASH_DIR
        if not directory.is_dir():
            return []
        items = [
            {"name": path.name, "cid": _cid_from_trash(path.name), "path": str(path)}
            for path in directory.iterdir()
            if path.is_dir()
        ]
        return sorted(items, key=lambda item: item["name"], reverse=True)

    def restore(self, trash_name: str) -> str:
        """从回收站恢复;目标 cid 已存在则拒绝。返回 cid。"""
        source = self.root / TRASH_DIR / trash_name
        if not source.is_dir():
            raise FileNotFoundError(f"回收站里没有:{trash_name}")
        cid = _cid_from_trash(trash_name)
        if self.find(cid) is not None:
            raise FileExistsError(f"角色已存在,不能恢复:{cid}")
        source.rename(self.root / cid)
        return cid

    def purge(self, trash_name: str) -> None:
        """彻底删除回收站里的角色目录(记忆库不在这里删,另走记忆库管理)。"""
        source = self.root / TRASH_DIR / trash_name
        if not source.is_dir():
            raise FileNotFoundError(f"回收站里没有:{trash_name}")
        shutil.rmtree(source)

    # ---------------------------------------------------------------- 默认角色

    def _marker(self) -> Path:
        return self.root.parent / "state" / SEED_MARKER

    def _mark_seeded(self) -> None:
        marker = self._marker()
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"seeded": True}), "utf-8")

    def seeded(self) -> bool:
        marker = self._marker()
        if not marker.is_file():
            return False
        try:
            return bool(json.loads(marker.read_text("utf-8")).get("seeded"))
        except OSError, ValueError:
            return False

    def seed_default(self) -> str | None:
        """首次启动播种默认角色(持久标记;删光后不再复活)。"""
        existing = self.cids()
        if existing:
            return existing[0]
        if self.seeded():
            return None
        return self.create().cid

    def resolve(self, cid: str | None = None) -> str:
        """选定 cid:显式给的校验存在;否则取默认 / 首次播种。"""
        if cid:
            actual = self.find(cid)
            if actual is None:
                raise FileNotFoundError(self._missing(cid))
            return actual
        existing = self.cids()
        if existing:
            return existing[0]
        seeded = self.seed_default()
        if seeded is None:
            raise FileNotFoundError("还没有任何角色:请创建角色(aris character new)")
        return seeded

    def _missing(self, cid: str) -> str:
        known = "、".join(self.cids()) or "无"
        return f"角色不存在:{cid}(现有:{known})"


def _cid_from_trash(name: str) -> str:
    """`<cid>-<YYYYMMDD>-<HHMMSS>` → cid(cid 自身可能带连字符,从右侧剥时间戳)。"""
    return name.rsplit("-", 2)[0] if name.count("-") >= 2 else name


def characters_root(data_dir: Path | None = None) -> Path:
    """角色根目录 `<data_dir>/characters/`。"""
    if data_dir is None:
        from ..infra.settings import get_settings

        data_dir = get_settings().data_dir
    return Path(data_dir) / CHARACTERS_DIR


_store: CharacterStore | None = None


def get_store() -> CharacterStore:
    """进程级角色仓库(默认指向 `settings.data_dir/characters`)。"""
    global _store
    if _store is None:
        _store = CharacterStore(characters_root())
    return _store


def reset_store() -> None:
    """丢掉缓存的门面(换 data_dir / 测试用)。"""
    global _store
    _store = None


__all__ = [
    "CHARACTERS_DIR",
    "CHARACTER_FILE",
    "PROMPT_FILE",
    "SEED_MARKER",
    "TRASH_DIR",
    "CharacterInfo",
    "CharacterProfile",
    "CharacterStore",
    "characters_root",
    "get_store",
    "new_cid",
    "reset_store",
    "validate_cid",
]
