"""备份与恢复的数据结构（S3）。

契约见 `docs/process/v1.0.0-plan.md` §3.4 / §4.19。本模块只放纯数据与异常，
不做 I/O，便于单测。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# manifest 格式版本（读旧包时按它选解析器；见 §4.19）
FORMAT_VERSION = 1

# 压缩方式
COMPRESSION_ZSTD = "zstd"
COMPRESSION_GZIP = "gz"
COMPRESSIONS: tuple[str, ...] = (COMPRESSION_ZSTD, COMPRESSION_GZIP)

# manifest 必须有的字段（缺一即视为损坏，不猜）
REQUIRED_FIELDS: tuple[str, ...] = (
    "format_version",
    "created_at",
    "app_version",
    "cfid",
    "full",
    "compression",
    "file_count",
    "total_bytes",
    "payload_sha256",
)


class BackupError(RuntimeError):
    """备份 / 恢复相关错误（可操作、可展示给用户）。"""


@dataclass(frozen=True)
class BackupInfo:
    """一份备份包的元信息（列表页与 CLI 共用）。"""

    name: str
    path: Path
    size_bytes: int
    created_at: str
    app_version: str
    cfid: str
    full: bool
    notes: str = ""
    format_version: int = FORMAT_VERSION

    @property
    def has_sha256(self) -> bool:
        """旁车校验文件是否存在。"""
        return self.path.with_name(self.path.name + ".sha256").is_file()


@dataclass(frozen=True)
class Manifest:
    """归档根的 `manifest.json`（字段见 §3.4「存放与清单」）。"""

    format_version: int
    created_at: str
    app_version: str
    db_schema_version: int | None
    platform: str
    arch: str
    cfid: str
    full: bool
    excluded: tuple[str, ...]
    compression: str
    file_count: int
    total_bytes: int
    notes: str
    contains_secrets: bool
    payload_sha256: str

    def to_dict(self) -> dict[str, Any]:
        """序列化成 `manifest.json` 的形态。"""
        return {
            "format_version": self.format_version,
            "created_at": self.created_at,
            "app_version": self.app_version,
            "db_schema_version": self.db_schema_version,
            "platform": self.platform,
            "arch": self.arch,
            "cfid": self.cfid,
            "full": self.full,
            "excluded": list(self.excluded),
            "compression": self.compression,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "notes": self.notes,
            "contains_secrets": self.contains_secrets,
            "payload_sha256": self.payload_sha256,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Manifest:
        """从 JSON 读回；缺字段直接报错（不猜默认值）。"""
        missing = [key for key in REQUIRED_FIELDS if key not in raw]
        if missing:
            raise BackupError(f"manifest 缺少字段：{', '.join(missing)}")
        try:
            return cls(
                format_version=int(raw["format_version"]),
                created_at=str(raw["created_at"]),
                app_version=str(raw["app_version"]),
                db_schema_version=(
                    int(raw["db_schema_version"])
                    if raw.get("db_schema_version") is not None
                    else None
                ),
                platform=str(raw.get("platform", "")),
                arch=str(raw.get("arch", "")),
                cfid=str(raw["cfid"]),
                full=bool(raw["full"]),
                excluded=tuple(str(item) for item in raw.get("excluded") or ()),
                compression=str(raw["compression"]),
                file_count=int(raw["file_count"]),
                total_bytes=int(raw["total_bytes"]),
                notes=str(raw.get("notes", "")),
                contains_secrets=bool(raw.get("contains_secrets", False)),
                payload_sha256=str(raw["payload_sha256"]),
            )
        except (TypeError, ValueError) as exc:
            raise BackupError(f"manifest 字段类型不对：{exc}") from exc


@dataclass
class BackupResult:
    """一次备份的结果。"""

    path: Path
    info: BackupInfo
    duration_s: float
    excluded: tuple[str, ...] = field(default_factory=tuple)


@dataclass
class RestoreResult:
    """一次恢复的结果。"""

    restored_from: Path
    pre_restore_snapshot: Path | None
    duration_s: float
    warnings: tuple[str, ...] = field(default_factory=tuple)


def backup_filename(app_version: str, when: datetime, cfid: str, compression: str) -> str:
    """`<app_version>-<YYYYMMDDTHHMMSSZ>-<cfid>.tar.<suffix>`。"""
    stamp = when.strftime("%Y%m%dT%H%M%SZ")
    suffix = "zst" if compression == COMPRESSION_ZSTD else "gz"
    return f"{app_version}-{stamp}-{cfid}.tar.{suffix}"


__all__ = [
    "COMPRESSIONS",
    "COMPRESSION_GZIP",
    "COMPRESSION_ZSTD",
    "FORMAT_VERSION",
    "REQUIRED_FIELDS",
    "BackupError",
    "BackupInfo",
    "BackupResult",
    "Manifest",
    "RestoreResult",
    "backup_filename",
]
