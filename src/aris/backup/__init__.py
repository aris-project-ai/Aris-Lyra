"""备份与恢复（S3）。

对外只暴露总线服务与模块级 register()：

- `backup.create` / `backup.list` / `backup.restore` / `backup.delete` / `backup.verify`
- `backup.dir`（备份目录，WebUI 展示用）
- 事件 `system.freeze` / `system.thaw` 在备份流程里发出（当前无订阅者，将来模块自行 drain）

`__init__` 只做定义 / re-export，`provide()` 收进 `register()`（AGENTS §6）。
"""

from __future__ import annotations

from typing import Any

from .models import BackupError, BackupInfo, BackupResult, Manifest, RestoreResult
from .service import (
    backups_dir,
    create_backup,
    delete_backup,
    list_backups,
    restore_backup,
    verify_backup,
)


def _create(**kwargs: Any) -> dict[str, Any]:
    """总线服务：打一份备份（参数同 `create_backup`）；返回可 JSON 化的摘要。"""
    result = create_backup(**kwargs)
    return {
        "path": str(result.path),
        "name": result.info.name,
        "size_bytes": result.info.size_bytes,
        "duration_s": round(result.duration_s, 2),
        "excluded": list(result.excluded),
        "full": result.info.full,
        "notes": result.info.notes,
    }


def _list() -> list[dict[str, Any]]:
    """总线服务：列出备份（JSON 化，给 CLI / WebUI 共用）。"""
    return [
        {
            "name": info.name,
            "path": str(info.path),
            "size_bytes": info.size_bytes,
            "created_at": info.created_at,
            "app_version": info.app_version,
            "cfid": info.cfid,
            "full": info.full,
            "notes": info.notes,
        }
        for info in list_backups()
    ]


def _restore(path: str, **kwargs: Any) -> dict[str, Any]:
    """总线服务：从备份恢复；返回摘要。"""
    from pathlib import Path

    result = restore_backup(Path(path), **kwargs)
    return {
        "restored_from": str(result.restored_from),
        "pre_restore_snapshot": (
            str(result.pre_restore_snapshot) if result.pre_restore_snapshot else None
        ),
        "duration_s": round(result.duration_s, 2),
        "warnings": list(result.warnings),
    }


def _delete(path: str) -> bool:
    """总线服务：删除备份。"""
    from pathlib import Path

    delete_backup(Path(path))
    return True


def _verify(path: str) -> list[str]:
    """总线服务：校验备份，返回警告列表。"""
    from pathlib import Path

    return verify_backup(Path(path))


def _dir() -> str:
    """总线服务：备份目录路径。"""
    return str(backups_dir())


def register() -> None:
    """注册 backup 的总线服务（由组装根按模块开关显式调用）。"""
    from ..core import provide

    provide("backup.create", _create)
    provide("backup.list", _list)
    provide("backup.restore", _restore)
    provide("backup.delete", _delete)
    provide("backup.verify", _verify)
    provide("backup.dir", _dir)


__all__ = [
    "BackupError",
    "BackupInfo",
    "BackupResult",
    "Manifest",
    "RestoreResult",
    "backups_dir",
    "register",
]
