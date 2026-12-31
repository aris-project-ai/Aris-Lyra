""" "backup 命令域：数据备份。"""

from __future__ import annotations

import argparse
from pathlib import Path

from aris.i18n import t


def _cmd_backup(args: argparse.Namespace) -> int:
    """备份与恢复：create / list / restore / delete / verify（S3）。"""

    from aris.backup import BackupError
    from aris.backup.service import (
        backups_dir,
        create_backup,
        delete_backup,
        list_backups,
        restore_backup,
        verify_backup,
    )

    action = args.backup_command

    try:
        if action == "create":
            result = create_backup(full=args.full, notes=args.notes or "", force=args.force)
            print(t("cli.backup.created", path=result.path))
            print(t("cli.backup.created_meta", size=result.info.size_bytes, files=result.info.name))
            if result.excluded:
                print(t("cli.backup.excluded", names=", ".join(result.excluded)))
            print(t("cli.backup.duration", seconds=f"{result.duration_s:.1f}"))
            return 0

        if action == "list":
            infos = list_backups()
            if not infos:
                print(t("cli.backup.empty", dir=backups_dir()))
                return 0
            print(t("cli.backup.list_header", dir=backups_dir(), count=len(infos)))
            for info in infos:
                print(
                    t(
                        "cli.backup.list_row",
                        name=info.name,
                        size=info.size_bytes,
                        version=info.app_version,
                        full="full" if info.full else "lite",
                        notes=info.notes,
                    )
                )
            return 0

        if action == "restore":
            package = Path(args.path)
            if not args.yes:
                print(t("cli.backup.restore_warning", path=package))
                answer = input(t("cli.backup.confirm"))
                if answer.strip().lower() not in ("y", "yes"):
                    print(t("cli.backup.cancelled"))
                    return 0
            restored = restore_backup(package)
            print(t("cli.backup.restored", path=restored.restored_from))
            if restored.pre_restore_snapshot:
                print(t("cli.backup.snapshot", path=restored.pre_restore_snapshot))
            for warning in restored.warnings:
                print(t("cli.backup.warning", text=warning))
            return 0

        if action == "delete":
            delete_backup(Path(args.path))
            print(t("cli.backup.deleted", path=args.path))
            return 0

        if action == "verify":
            warnings = verify_backup(Path(args.path))
            print(t("cli.backup.verified", path=args.path))
            for warning in warnings:
                print(t("cli.backup.warning", text=warning))
            return 0
    except BackupError as exc:
        print(t("cli.backup.error", error=exc))
        return 1

    print(t("common.unknown_subcommand", command="backup", value=action))
    return 2
