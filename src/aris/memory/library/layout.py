"""记忆库的物理位置推导（`MEMORY.md` §1.1）。

一个记忆库 = 一个独立存储实例：

- **full** = 一个 PG schema，名字 `mem_<library_id 前 12 位>`；
- **lite** = 一个 SQLite 文件 `<data>/memory/libraries/<library_id>.sqlite`。

物理位置**由 `library_id` 推导**，不存注册表：`character.toml` 只存 `library_id`，
位置一算就出来。这样没有「注册表说在 A、实际在 B」的第二个真相源。

打开时**先探 lite 文件、再探 PG schema**——只用 lite 的用户不需要装 PG。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ...infra import paths

# schema 名 / 文件名的稳定前缀
SCHEMA_PREFIX = "mem_"
LIBRARIES_DIR = "libraries"
MEDIA_DIR = "media"
# 库 id 前多少位进 schema 名（够区分、又短到不占满标识符长度）
SCHEMA_ID_LEN = 12

# library_id 必须是 uuid 形态（小写十六进制 + 连字符）；不校验会让 schema 名可变
_LIBRARY_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class LibraryPathError(ValueError):
    """库 id 或路径推导非法。"""


def validate_library_id(library_id: str) -> str:
    """校验 `library_id` 是规范 uuid 形态，返回原值。

    这是**安全边界**：`library_id` 会拼进 PG schema 名与文件路径，
    不校验就等于把目录穿越 / SQL 标识符注入的入口敞开。
    """
    if not isinstance(library_id, str) or not _LIBRARY_ID.match(library_id.strip()):
        raise LibraryPathError(f"library_id 必须是 uuid 形态，收到 {library_id!r}")
    return library_id.strip()


def schema_name(library_id: str) -> str:
    """full 库的 PG schema 名：`mem_<id 前 12 位>`（去掉 uuid 的连字符）。"""
    clean = validate_library_id(library_id).replace("-", "")
    return f"{SCHEMA_PREFIX}{clean[:SCHEMA_ID_LEN]}"


def libraries_root() -> Path:
    """lite 库文件根目录 `<data>/memory/libraries/`。"""
    return paths.memory_dir() / LIBRARIES_DIR


def media_root() -> Path:
    """记忆媒体根目录 `<data>/memory/media/`（图片 / 语音文件）。"""
    return paths.memory_dir() / MEDIA_DIR


def sqlite_path(library_id: str) -> Path:
    """lite 库文件路径 `<data>/memory/libraries/<library_id>.sqlite`。"""
    return libraries_root() / f"{validate_library_id(library_id)}.sqlite"


@dataclass(frozen=True)
class LibraryLocation:
    """一个库的物理位置（两种后端各一条路径，各由 id 推导）。"""

    library_id: str
    schema: str
    sqlite: Path

    @property
    def exists_lite(self) -> bool:
        return self.sqlite.is_file()


def locate(library_id: str) -> LibraryLocation:
    """由 `library_id` 算出两种后端的位置（**不检查存在性**）。"""
    clean = validate_library_id(library_id)
    return LibraryLocation(library_id=clean, schema=schema_name(clean), sqlite=sqlite_path(clean))


def id_from_schema(schema: str) -> str | None:
    """从 schema 名反推**不完整**的 library_id（只有前 12 位）。

    反向推导拿不到完整 uuid，所以列库时**必须读库内的 `memory_library.library_id`**，
    不能用 schema 名反推。这个函数只用于「是不是我们的 schema」这类前缀判断。
    """
    return schema[len(SCHEMA_PREFIX) :] if schema.startswith(SCHEMA_PREFIX) else None


def id_from_sqlite(path: Path) -> str | None:
    """从 lite 文件名反推 library_id（文件名就是完整 id，可以反推）。"""
    name = path.name
    if not name.endswith(".sqlite"):
        return None
    candidate = name.removesuffix(".sqlite")
    try:
        return validate_library_id(candidate)
    except LibraryPathError:
        return None


def list_sqlite_files() -> list[Path]:
    """扫描 lite 库文件（目录不存在 = 空列表，不自动创建）。"""
    root = libraries_root()
    if not root.is_dir():
        return []
    return sorted(root.glob("*.sqlite"))


def ensure_lite_dirs() -> list[str]:
    """幂等创建 lite 库与媒体目录，返回**本次新建**的相对路径。

    只在真的要写 lite 库 / 存媒体时调；启动时不建（「首次启动不建任何记忆表」）。
    """
    created: list[str] = []
    for directory in (libraries_root(), media_root()):
        if not directory.exists():
            directory.mkdir(parents=True, exist_ok=True)
            created.append(directory.name)
    return created


__all__ = [
    "LIBRARIES_DIR",
    "MEDIA_DIR",
    "SCHEMA_ID_LEN",
    "SCHEMA_PREFIX",
    "LibraryLocation",
    "LibraryPathError",
    "ensure_lite_dirs",
    "id_from_schema",
    "id_from_sqlite",
    "libraries_root",
    "list_sqlite_files",
    "locate",
    "media_root",
    "schema_name",
    "sqlite_path",
    "validate_library_id",
]
