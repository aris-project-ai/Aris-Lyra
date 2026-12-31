"""WebUI 密码写入 `secrets.toml`（0600）。

密码只写 **hash**（`[webui] password_hash`），不落明文；写入时保留文件里其他键与注释。
写完清掉密钥缓存，当前进程立即生效。
"""

from __future__ import annotations

import contextlib
import os
import tomllib
from pathlib import Path

import tomlkit

from ..infra import paths
from .password import hash_password

WEBUI_SECTION = "webui"
HASH_FIELD = "password_hash"
LEGACY_FIELD = "password"


def _secrets_path() -> Path:
    path = paths.secrets_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _load_doc() -> tomlkit.TOMLDocument:
    """读现有 secrets.toml（保留注释与键）；不存在则空文档。"""
    path = _secrets_path()
    if path.is_file():
        try:
            return tomlkit.parse(path.read_text(encoding="utf-8"))
        except OSError, tomllib.TOMLDecodeError:
            pass  # 坏了就重建，调用方会重新写
    return tomlkit.document()


def _write_doc(doc: tomlkit.TOMLDocument) -> Path:
    """原子写 + 0600。"""
    path = _secrets_path()
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(tomlkit.dumps(doc), encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(tmp, 0o600)
    tmp.replace(path)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return path


def write_password_hash(password: str) -> Path:
    """写入密码哈希；顺带删掉旧的明文键。"""
    from ..infra.settings import load_secrets

    doc = _load_doc()
    section = doc.setdefault(WEBUI_SECTION, tomlkit.table())
    section[HASH_FIELD] = hash_password(password)
    if LEGACY_FIELD in section:
        del section[LEGACY_FIELD]
    path = _write_doc(doc)
    load_secrets.cache_clear()  # 当前进程立即生效
    return path


def clear_password() -> bool:
    """删除密码（hash 与旧明文都删）。返回是否真的改动了文件。"""
    from ..infra.settings import load_secrets

    doc = _load_doc()
    section = doc.get(WEBUI_SECTION)
    changed = False
    if section is not None:
        for field in (HASH_FIELD, LEGACY_FIELD):
            if field in section:
                del section[field]
                changed = True
    if changed:
        _write_doc(doc)
        load_secrets.cache_clear()
    return changed


__all__ = ["HASH_FIELD", "LEGACY_FIELD", "WEBUI_SECTION", "clear_password", "write_password_hash"]
