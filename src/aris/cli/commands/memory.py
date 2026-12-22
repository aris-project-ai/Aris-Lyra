"""memory 命令域:记忆库级运维(重建向量 / 互转 / 旧库清理)。

这几个命令都有破坏性:默认要连按两次 `y` 确认(`-y` 跳过)。
"""

from __future__ import annotations

import argparse

from aris.i18n import t


def _confirm(*, yes: bool) -> bool:
    """危险操作:默认连按两次 y 才继续。"""
    if yes:
        return True
    for _ in range(2):
        answer = input(t("cli.memory.confirm")).strip().lower()
        if answer != "y":
            print(t("cli.memory.cancelled"))
            return False
    return True


def _progress(table: str, done: int, total: int) -> None:
    print(t("cli.memory.progress", table=table, done=done, total=total))


def _cmd_memory(args: argparse.Namespace) -> int:
    """记忆库运维:rebuild-vectors / convert / cleanup-vectors / retired。"""

    from aris.core import call
    from aris.serve import assemble

    assemble()
    action = args.memory_command
    library = getattr(args, "library", None)
    try:
        if action == "rebuild-vectors":
            if not library:
                print(t("cli.memory.need_library"))
                return 2
            print(t("cli.memory.rebuild_warning"))
            if not _confirm(yes=args.yes):
                return 1
            from aris.memory.library.rebuild import rebuild_vectors

            with call("store.connect") as conn:
                result = rebuild_vectors(conn, library, progress=_progress)
            if not result.get("changed"):
                print(t("cli.memory.rebuild_noop"))
                return 0
            print(
                t(
                    "cli.memory.rebuild_done",
                    dimension=result["dimension"],
                    retired=result["retired"],
                )
            )
            return 0
        if action == "convert":
            if not library or not args.to:
                print(t("cli.memory.need_library"))
                return 2
            print(t("cli.memory.convert_warning"))
            if not _confirm(yes=args.yes):
                return 1
            from aris.memory.library.convert import convert_library

            with call("store.connect") as conn:
                result = convert_library(library, args.to, conn=conn)
            print(t("cli.memory.convert_done", backend=result["backend"], library=library))
            return 0
        if action == "cleanup-vectors":
            from aris.memory.library.rebuild import cleanup_retired

            with call("store.connect") as conn:
                dropped = cleanup_retired(conn, retention_days=args.days)
            print(t("cli.memory.cleanup_done", count=len(dropped)))
            return 0
        if action == "retired":
            from aris.memory.library.rebuild import list_retired

            with call("store.connect") as conn:
                items = list_retired(conn, library)
            for item in items:
                created = item["created_at"].isoformat() if item["created_at"] else "?"
                print(f"{item['schema']}  {created}")
            if not items:
                print(t("cli.memory.no_retired"))
            return 0
    except Exception as exc:  # noqa: BLE001 —— CLI 边界统一成一行错误
        print(t("cli.memory.failed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    print(t("cli.memory.unknown", action=action or ""))
    return 2


__all__ = ["_cmd_memory"]
