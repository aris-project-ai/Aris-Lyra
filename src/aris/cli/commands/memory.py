"""memory 命令域:记忆库运维与内容管理(能力 ≥ 前端,`MEMORY.md` §15)。

- 内容:条目列表 / 检索 / 随机回忆 / 时间轴 / 权重 / 标重要 / 钉住 / 可见性 / 硬删除;
- 人物:实体列表 / 合并 / 改名;事实列表 / 更正 / 撤回;印象、归属、重要度、固定位;
- 笔记:列表 / 搜索 / 查看 / 编辑 / 删除;
- 运维:迁移、重建向量、互转、快照清理。

业务动作都在 `memory.admin`(WebUI 经总线用同一套),本文件只做参数解析与终端输出。
危险操作默认交互确认(`-y` 跳过)。数据行本身不进 i18n。
"""

from __future__ import annotations

import argparse
from typing import Any

from aris.core.bus.memory.libraries import create as bus_memory_libraries_create
from aris.core.bus.memory.libraries import list as bus_memory_libraries_list
from aris.core.bus.memory.timeline import conversations as bus_memory_timeline_conversations
from aris.core.bus.memory.timeline import recompute as bus_memory_timeline_recompute
from aris.i18n import t


def _confirm(*, yes: bool, times: int = 2) -> bool:
    """危险操作:默认连按 `times` 次 y。"""
    if yes:
        return True
    for _ in range(times):
        if input(t("cli.memory.confirm")).strip().lower() != "y":
            print(t("cli.memory.cancelled"))
            return False
    return True


def _progress(table: str, done: int, total: int) -> None:
    print(t("cli.memory.progress", table=table, done=done, total=total))


def _cid(args: argparse.Namespace) -> str | None:
    """取角色 cid:显式 --cid,否则按记忆库绑定反查角色。"""
    explicit = getattr(args, "cid", None)
    if explicit:
        return explicit
    library = getattr(args, "library", "") or ""
    if not library:
        return None
    try:
        from aris.character import get_store

        for role in get_store().list():
            if role.library_id == library:
                return role.cid
    except Exception:  # noqa: BLE001
        return None
    return None


def _need_cid(args: argparse.Namespace) -> str | None:
    cid = _cid(args)
    if not cid:
        print(t("cli.memory.need_cid"))
    return cid


def _need_library(args: argparse.Namespace) -> str | None:
    library = getattr(args, "library", "") or ""
    if not library:
        print(t("cli.memory.need_library"))
        return None
    return library


# ------------------------------------------------------------------ 条目


def _cmd_entries(args: argparse.Namespace) -> int:
    """list / search / recall / open。"""
    from aris.memory import admin

    action = args.memory_command
    library = _need_library(args)
    cid = _need_cid(args)
    if not library or not cid:
        return 2
    try:
        if action == "search":
            for item in admin.search_entries(
                library, cid, args.query, scope=args.scope, limit=args.limit
            ):
                stamp = f"{item['occurred_from']:%Y-%m-%d %H:%M}"
                print(f"{item['item_id']}  {item['kind']}  {stamp}  {item['content'][:80]}")
        elif action == "recall":
            for entry in admin.recall_entries(library, cid, limit=args.limit):
                print(
                    f"{entry['entry_id']}  {entry['occurred_from']:%Y-%m-%d %H:%M}  "
                    f"{entry['content'][:80]}"
                )
        elif action == "open":
            opened = admin.get_entry(library, cid, args.entry_id)
            if opened is None:
                print(t("cli.memory.not_found"))
                return 1
            print(
                f"{opened['entry_id']}  {opened['kind']}  preset={opened['preset']}  "
                f"weight={opened['weight']}"
            )
            print(f"{opened['occurred_from'].isoformat()}  visibility={opened['visibility']}")
            print(opened["content"])
        else:
            for entry in admin.list_entries(
                library,
                cid,
                kind=args.kind,
                preset=args.preset,
                limit=args.limit,
            ):
                print(
                    f"{entry['entry_id']}  {entry['kind']:18s} {entry['preset']:5s} "
                    f"w={entry['weight']:5d} {entry['occurred_from']:%Y-%m-%d %H:%M}  "
                    f"{(entry['brief'] or entry['content'])[:60]}"
                )
    except Exception as exc:  # noqa: BLE001
        print(t("cli.memory.failed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    return 0


def _cmd_entry_write(args: argparse.Namespace) -> int:
    """set-weight / mark-important / pin / hide / purge。"""
    from aris.memory import admin

    library = _need_library(args)
    cid = _need_cid(args)
    if not library or not cid:
        return 2
    action = args.memory_command
    if action == "purge" and not _confirm(yes=args.yes):
        return 1
    kwargs: dict[str, Any] = {}
    if action == "set-weight":
        kwargs["weight"] = int(args.weight)
    elif action == "hide":
        kwargs["visibility"] = args.visibility
    try:
        admin.patch_entry(library, cid, args.entry_id, action, **kwargs)
    except Exception as exc:  # noqa: BLE001
        print(t("cli.memory.failed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    print(t("cli.memory.done", entry=args.entry_id))
    return 0


# ------------------------------------------------------------------ 人物 / 事实


def _cmd_people(args: argparse.Namespace) -> int:
    """entities / facts / impression / owner / importance / pin-person。"""
    from aris.memory import admin

    library = _need_library(args)
    cid = _need_cid(args)
    if not library or not cid:
        return 2
    action = args.memory_command
    sub = getattr(args, "people_command", None)
    try:
        if action == "entities":
            if sub == "list":
                for entity in admin.list_people(library, cid, with_card_only=args.with_card):
                    print(
                        f"{entity['entity_id']}  {entity['type']:6s} {entity['name']}  "
                        f"importance={entity['importance']} owner={entity['is_owner']}"
                    )
            elif sub == "merge":
                stats = admin.merge_people(library, cid, args.canonical, args.others)
                print(
                    t(
                        "cli.memory.merged",
                        merged=stats["merged"],
                        identities=stats["identities"],
                        facts=stats["facts"],
                    )
                )
            else:
                admin.rename_person(library, cid, args.entity_id, args.name)
                print(t("cli.memory.done", entry=args.entity_id))
            return 0
        if action == "facts":
            if sub == "list":
                for fact in admin.list_facts(library, cid, args.entity):
                    print(
                        f"{fact['fact_id']}  {fact['predicate']:10s} {fact['value']}  "
                        f"conf={fact['confidence']:.2f} src={fact['source_kind']} "
                        f"status={fact['status']}"
                    )
            elif sub == "edit":
                changes: dict[str, Any] = {}
                if args.object is not None:
                    changes["object_literal"] = args.object
                if args.confidence is not None:
                    changes["confidence"] = args.confidence
                if args.status is not None:
                    changes["status"] = args.status
                if not changes:
                    print(t("cli.memory.nothing_to_change"))
                    return 0
                result = admin.update_fact(library, cid, args.fact_id, **changes)
                print(t("cli.memory.fact_updated", old=args.fact_id, new=result["new"]))
            else:
                result = admin.remove_fact(library, cid, args.fact_id)
                print(t("cli.memory.done", entry=f"{args.fact_id} ({result['count']})"))
            return 0
        if action == "impression":
            if sub == "show":
                person = admin.get_person(library, cid, args.entity)
                print(person["impression"] or t("cli.memory.empty"))
            elif sub == "clear":
                admin.set_impression(library, cid, args.entity, "")
                print(t("cli.memory.done", entry=args.entity))
            else:
                result = admin.set_impression(library, cid, args.entity, args.text)
                print(t("cli.memory.done", entry=result["entity_id"]))
            return 0
        if action == "owner":
            if sub == "show":
                owners = [
                    p
                    for p in admin.list_people(library, cid, with_card_only=False)
                    if p["is_owner"]
                ]
                print(owners[0]["name"] if owners else t("cli.memory.empty"))
            elif sub == "clear":
                admin.set_owner(library, cid, None)
                print(t("cli.memory.done", entry="owner"))
            else:
                admin.set_owner(library, cid, args.entity)
                print(t("cli.memory.done", entry=args.entity))
            return 0
        if action == "importance":
            if sub == "show":
                print(admin.get_person(library, cid, args.entity)["importance"])
            else:
                admin.set_importance(library, cid, args.entity, args.value)
                print(t("cli.memory.done", entry=args.entity))
            return 0
        if action == "pin-person":
            admin.pin_person(library, cid, args.entity, sub == "set")
            print(t("cli.memory.done", entry=args.entity))
            return 0
    except Exception as exc:  # noqa: BLE001
        print(t("cli.memory.failed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    print(t("cli.memory.unknown", action=action or ""))
    return 2


# ------------------------------------------------------------------ 笔记


def _cmd_notes(args: argparse.Namespace) -> int:
    """notes list / search / show / edit / remove(每角色独立 SQLite)。"""
    from aris.memory import admin

    cid = _cid(args)
    if not cid:
        print(t("cli.memory.need_cid"))
        return 2
    action = args.notes_command
    try:
        if action in ("list", "search"):
            for note in admin.notes_list(cid, args.query if action == "search" else ""):
                title = (note["content"].splitlines() or [""])[0]
                print(f"{note['note_id']}  {title}")
            return 0
        if action == "show":
            found = admin.note_read(cid, args.note_id)
            if found is None:
                print(t("cli.memory.not_found"))
                return 1
            print(found["content"])
            return 0
        if action == "edit":
            text = args.content
            if text is None:
                text = input(t("cli.memory.note_input"))
            print(admin.note_write(cid, text, args.note_id or None)["note_id"])
            return 0
        if action == "remove":
            admin.note_delete(cid, args.note_id)
            print(t("cli.memory.done", entry=args.note_id))
            return 0
    except Exception as exc:  # noqa: BLE001
        print(t("cli.memory.failed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    return 2


# ------------------------------------------------------------------ 库


def _cmd_library(args: argparse.Namespace) -> int:
    """library create / list(库本身,不是库里的条目)。"""

    try:
        if args.library_command == "create":
            info = bus_memory_libraries_create(args.name, args.backend)
            print(f"{info['library_id']}  {info['backend']}  {info['name']}")
        else:
            for item in bus_memory_libraries_list() or []:
                head = f"{item['library_id']}  {item['backend']:5s}"
                print(f"{head} {item['name']}  {item.get('embedding_model') or '-'}")
    except Exception as exc:  # noqa: BLE001
        print(t("cli.memory.failed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    return 0


# ------------------------------------------------------------------ 时间轴 / 迁移


def _cmd_timeline(args: argparse.Namespace) -> int:

    cid = _need_cid(args)
    if not cid:
        return 2
    if args.recompute:
        print(bus_memory_timeline_recompute(cid))
        return 0
    for item in bus_memory_timeline_conversations(cid) or []:
        print(
            f"{item['started_at']} ~ {item['ended_at']}  "
            f"messages={item['message_count']}  {item['conversation_id']}"
        )
    return 0


def _cmd_migrate(args: argparse.Namespace) -> int:
    """把一个(或全部)记忆库结构升到最新。"""
    from aris.memory import admin

    try:
        results = admin.migrate(args.library or None)
    except Exception as exc:  # noqa: BLE001
        print(t("cli.memory.failed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    if not results:
        print(t("cli.memory.empty"))
        return 0
    for item in results:
        if item.get("error"):
            print(f"{item['library_id']}: {item['error']}")
        else:
            print(f"{item['library_id']}: {item['applied']} applied")
    return 0


# ------------------------------------------------------------------ 运维(已有)


def _cmd_maintenance(args: argparse.Namespace) -> int:
    """rebuild-vectors / convert / cleanup-vectors / retired / snapshot…。"""
    from aris.memory import admin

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
            result = admin.rebuild_vectors(library, progress=_progress)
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
            result = admin.convert(library, args.to)
            print(t("cli.memory.convert_done", backend=result["backend"], library=library))
            return 0
        if action == "snapshot":
            if not library:
                print(t("cli.memory.need_library"))
                return 2
            info = admin.snapshot(library, args.notes or "")
            print(t("cli.memory.snapshot_done", path=info["path"], size=info["size_bytes"]))
            return 0
        if action == "snapshots":
            for item in admin.snapshots(library or None):
                head = f"{item['created_at']}  {item['backend']:4s}"
                print(f"{head} {item['size_bytes']:10d}  {item['path']}")
            return 0
        if action == "snapshot-restore":
            if not library:
                print(t("cli.memory.need_library"))
                return 2
            print(t("cli.memory.convert_warning"))
            if not _confirm(yes=args.yes):
                return 1
            print(admin.restore_snapshot(library, args.package))
            return 0
        if action == "cleanup-vectors":
            result = admin.cleanup_retired(args.days)
            print(t("cli.memory.cleanup_done", count=result["count"]))
            return 0
        if action == "retired":
            items = admin.retired(library)
            for item in items:
                created = item["created_at"].isoformat() if item["created_at"] else "?"
                print(f"{item['schema']}  {created}")
            if not items:
                print(t("cli.memory.no_retired"))
            return 0
    except Exception as exc:  # noqa: BLE001
        print(t("cli.memory.failed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    print(t("cli.memory.unknown", action=action or ""))
    return 2


def _cmd_memory(args: argparse.Namespace) -> int:
    """记忆命令域的总入口:按子命令分派。"""
    from aris.serve import assemble

    assemble()  # 幂等:命令都要总线服务(store.connect / memory.* / backup.*)
    action = args.memory_command
    if action in (
        "rebuild-vectors",
        "convert",
        "cleanup-vectors",
        "retired",
        "snapshot",
        "snapshots",
        "snapshot-restore",
    ):
        return _cmd_maintenance(args)
    if action in ("list", "search", "recall", "open"):
        return _cmd_entries(args)
    if action in ("set-weight", "mark-important", "pin", "hide", "purge"):
        return _cmd_entry_write(args)
    if action in ("entities", "facts", "impression", "owner", "importance", "pin-person"):
        return _cmd_people(args)
    if action == "notes":
        return _cmd_notes(args)
    if action == "library":
        return _cmd_library(args)
    if action == "timeline":
        return _cmd_timeline(args)
    if action == "migrate":
        return _cmd_migrate(args)
    print(t("cli.memory.unknown", action=action or ""))
    return 2


__all__ = ["_cmd_memory"]
