"""manifest 读写（S3）。

归档根放 `manifest.json`，字段见 `docs/process/v1.0.0-plan.md` §3.4；
版本字段的判定规则在 §4.19。本模块只负责写 / 读 / 校验动作，判定策略在 service。
"""

from __future__ import annotations

import json
from pathlib import Path

from .models import FORMAT_VERSION, BackupError, Manifest

MANIFEST_NAME = "manifest.json"


def write_manifest(package: Path, manifest: Manifest) -> None:
    """把 manifest 写进归档根（`package/` 目录形态，不是压缩包内部）。"""
    target = package / MANIFEST_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def read_manifest(package: Path) -> Manifest:
    """读并解析 manifest；缺失或损坏都抛 `BackupError`。"""
    target = package / MANIFEST_NAME
    if not target.is_file():
        raise BackupError(f"备份缺少 {MANIFEST_NAME}：{package}")
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BackupError(f"manifest 读取失败：{exc}") from exc
    if not isinstance(raw, dict):
        raise BackupError("manifest 顶层不是对象")
    return Manifest.from_dict(raw)


def check_versions(
    manifest: Manifest,
    *,
    current_format: int = FORMAT_VERSION,
    current_schema: int | None = None,
) -> tuple[list[str], list[str]]:
    """按 §4.19 判定版本字段，返回 (拒绝原因, 警告)。

    - `format_version` 比当前新 → 拒绝；更旧 → 允许（逐代解析器）；
    - `db_schema_version` 高于当前 → 拒绝；缺失 → 视为旧 schema，允许；
    - `app_version` 不同 → 警告（不拒绝）。
    """
    errors: list[str] = []
    warnings: list[str] = []

    if manifest.format_version > current_format:
        errors.append(
            f"备份格式版本 {manifest.format_version} 比当前程序（{current_format}）新，请先升级程序"
        )

    if (
        current_schema is not None
        and manifest.db_schema_version is not None
        and manifest.db_schema_version > current_schema
    ):
        errors.append(
            f"备份的数据库 schema 版本 {manifest.db_schema_version} 高于当前程序"
            f"（{current_schema}），旧程序打开新库会损坏数据"
        )
    if manifest.db_schema_version is None:
        warnings.append("备份未记录数据库 schema 版本（早期备份），恢复后会尝试跑迁移链")

    return errors, warnings


__all__ = ["MANIFEST_NAME", "check_versions", "read_manifest", "write_manifest"]
