"""memory 命令域:记忆库运维与内容管理(能力 ≥ 前端,`MEMORY.md` §15)。

- 内容:条目列表 / 检索 / 随机回忆 / 时间轴 / 权重 / 标重要 / 钉住 / 可见性 / 硬删除;
- 人物:实体列表 / 合并 / 改名;事实列表 / 更正 / 撤回;印象、归属、重要度、固定位;
- 笔记:列表 / 搜索 / 查看 / 编辑 / 删除;
- 运维:迁移、重建向量、互转、快照清理。

危险操作默认交互确认(`-y` 跳过)。输出是给人看的短文本 / 表格,数据行本身不进 i18n。
"""

from __future__ import annotations

import argparse
import random
from contextlib import ExitStack
from datetime import UTC, datetime
from typing import Any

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


def _with_library(args: argparse.Namespace, fn):
    """打开指定记忆库执行 fn(backend, conn);写操作统一提交。"""
    from aris.core import call
    from aris.memory.library.registry import open_library

    library = getattr(args, "library", "") or ""
    if not library:
        print(t("cli.memory.need_library"))
        return 2
    with ExitStack() as stack:
        conn = stack.enter_context(call("store.connect"))
        backend = stack.enter_context(open_library(library, conn=conn))
        if backend is None:
            print(t("cli.memory.library_missing"))
            return 1
        result = fn(backend, conn)
        if backend.backend == "lite":
            backend._conn.commit()
        else:
            conn.commit()
        return 0 if result is None else result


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


# ------------------------------------------------------------------ 条目


def _cmd_entries(args: argparse.Namespace) -> int:
    """list / search / recall / open。"""
    action = args.memory_command

    if action == "search":
        from aris.memory.recall.retrieve import retrieve

        def _search(backend, conn):
            cid = _need_cid(args)
            if not cid:
                return
            items = retrieve(
                backend,
                cid,
                args.query,
                scope=args.scope,
                limit=args.limit,
            )
            for item in items:
                stamp = f"{item.occurred_from:%Y-%m-%d %H:%M}"
                print(f"{item.item_id}  {item.kind}  {stamp}  {item.content[:80]}")

        return _with_library(args, _search)

    if action == "recall":
        from aris.memory.decay import entry_w_eff

        def _recall(backend, conn):
            cid = _need_cid(args)
            if not cid:
                return
            now = datetime.now(UTC)
            entries = backend.fetch_entries(cid, kinds=("event",), limit=500)
            pool = [(entry, entry_w_eff(entry, now)) for entry in entries]
            pool = [(entry, weight) for entry, weight in pool if weight >= 8]
            if not pool:
                print(t("cli.memory.empty"))
                return
            picked = random.choices(
                [entry for entry, _ in pool],
                weights=[w for _, w in pool],
                k=min(args.limit, len(pool)),
            )
            for entry in picked:
                print(
                    f"{entry.entry_id}  {entry.occurred_from:%Y-%m-%d %H:%M}  {entry.content[:80]}"
                )

        return _with_library(args, _recall)

    if action == "open":

        def _open(backend, conn):
            cid = _need_cid(args)
            if not cid:
                return
            entry = backend.get_entry(cid, args.entry_id)
            if entry is None:
                print(t("cli.memory.not_found"))
                return
            print(f"{entry.entry_id}  {entry.kind}  preset={entry.preset}  weight={entry.weight}")
            print(f"{entry.occurred_from.isoformat()}  visibility={entry.visibility}")
            print(entry.content)

        return _with_library(args, _open)

    def _list(backend, conn):
        cid = _need_cid(args)
        if not cid:
            return
        entries = backend.fetch_entries(
            cid,
            kinds=(args.kind,) if args.kind else None,
            presets=(args.preset,) if args.preset else None,
            limit=args.limit,
        )
        if not entries:
            print(t("cli.memory.empty"))
        for entry in entries:
            print(
                f"{entry.entry_id}  {entry.kind:18s} {entry.preset:5s} w={entry.weight:5d} "
                f"{entry.occurred_from:%Y-%m-%d %H:%M}  {(entry.brief or entry.content)[:60]}"
            )

    return _with_library(args, _list)


def _cmd_entry_write(args: argparse.Namespace) -> int:
    """set-weight / mark-important / pin / hide / purge。"""
    action = args.memory_command

    def _run(backend, conn):
        cid = _need_cid(args)
        if not cid:
            return
        entry = backend.get_entry(cid, args.entry_id)
        if entry is None:
            print(t("cli.memory.not_found"))
            return
        if action == "set-weight":
            weight = int(args.weight)
            if not 1 <= weight <= 2048:
                print(t("cli.memory.bad_weight"))
                return
            backend.patch_entry(cid, args.entry_id, weight=weight)
        elif action == "mark-important":
            backend.patch_entry(cid, args.entry_id, preset="core", weight=2048, importance=1.0)
        elif action == "pin":
            backend.patch_entry(cid, args.entry_id, pinned_at=datetime.now(UTC))
        elif action == "hide":
            backend.patch_entry(cid, args.entry_id, visibility=args.visibility)
        elif action == "purge":
            if not _confirm(yes=args.yes):
                return
            backend.hard_delete_entry(cid, args.entry_id)
        print(t("cli.memory.done", entry=args.entry_id))

    return _with_library(args, _run)


# ------------------------------------------------------------------ 人物 / 事实


def _cmd_people(args: argparse.Namespace) -> int:
    """entities / facts / impression / owner / importance / pin-person。"""
    action = args.memory_command

    def _run(backend, conn):
        cid = _need_cid(args)
        if not cid:
            return
        if action == "entities":
            if args.people_command == "list":
                for entity in backend.list_entities(cid, with_card_only=args.with_card):
                    print(
                        f"{entity.entity_id}  {entity.type:6s} {entity.name}  "
                        f"importance={entity.importance} owner={entity.is_owner}"
                    )
                return
            if args.people_command == "merge":
                from aris.memory.facts.entities import merge_entities

                stats = merge_entities(backend, cid, args.canonical, args.others)
                print(
                    t(
                        "cli.memory.merged",
                        merged=stats.merged,
                        identities=stats.identities,
                        facts=stats.facts,
                    )
                )
                return
            if args.people_command == "rename":
                entity = backend.get_entity(cid, args.entity_id)
                if entity is None:
                    print(t("cli.memory.not_found"))
                    return
                from dataclasses import replace

                backend.upsert_entity(replace(entity, name=args.name))
                print(t("cli.memory.done", entry=args.entity_id))
                return
        if action == "facts":
            if args.people_command == "list":
                facts = backend.active_facts(cid, subject_id=args.entity or None)
                for fact in facts:
                    value = fact.object_literal or fact.object_entity_id or ""
                    print(
                        f"{fact.fact_id}  {fact.predicate:10s} {value}  "
                        f"conf={fact.confidence:.2f} src={fact.source_kind} status={fact.status}"
                    )
                return
            if args.people_command == "edit":
                from aris.memory.facts.writer import update_fact

                changes: dict[str, Any] = {}
                if args.object is not None:
                    changes["object_literal"] = args.object
                if args.confidence is not None:
                    changes["confidence"] = args.confidence
                if args.status is not None:
                    changes["status"] = args.status
                if not changes:
                    print(t("cli.memory.nothing_to_change"))
                    return
                new_id = update_fact(backend, cid, args.fact_id, updated_by="user", **changes)
                print(t("cli.memory.fact_updated", old=args.fact_id, new=new_id))
                return
            if args.people_command == "remove":
                count = backend.supersede_fact(cid, args.fact_id, when=datetime.now(UTC))
                print(t("cli.memory.done", entry=f"{args.fact_id} ({count})"))
                return
        if action == "impression":
            entity = _person_or_error(backend, cid, args.entity)
            if entity is None:
                return
            if args.people_command == "show":
                print(entity.impression or t("cli.memory.empty"))
                return
            if args.people_command == "clear":
                backend.upsert_entity(_with(entity, impression=None))
                print(t("cli.memory.done", entry=entity.entity_id))
                return
            from aris.memory.tools import update_impression

            result = update_impression(backend, cid, entity.entity_id, args.text)
            print(result.get("error") or t("cli.memory.done", entry=entity.entity_id))
            return
        if action == "owner":
            if args.people_command == "show":
                owners = [entity for entity in backend.list_entities(cid) if entity.is_owner]
                print(owners[0].name if owners else t("cli.memory.empty"))
                return
            if args.people_command == "clear":
                for entity in backend.list_entities(cid):
                    if entity.is_owner:
                        backend.upsert_entity(_with(entity, is_owner=False))
                print(t("cli.memory.done", entry="owner"))
                return
            target = _person_or_error(backend, cid, args.entity)
            if target is None:
                return
            for entity in backend.list_entities(cid):
                if entity.is_owner and entity.entity_id != target.entity_id:
                    backend.upsert_entity(_with(entity, is_owner=False))
            backend.upsert_entity(_with(target, is_owner=True))
            print(t("cli.memory.done", entry=target.entity_id))
            return
        if action == "importance":
            if args.people_command == "show":
                entity = _person_or_error(backend, cid, args.entity)
                print(entity.importance if entity else t("cli.memory.empty"))
                return
            from aris.memory.tools import set_importance

            result = set_importance(backend, cid, args.entity, args.value)
            print(result.get("error") or t("cli.memory.done", entry=args.entity))
            return
        if action == "pin-person":
            entity = _person_or_error(backend, cid, args.entity)
            if entity is None:
                return
            pinned = datetime.now(UTC) if args.people_command == "set" else None
            backend.upsert_entity(_with(entity, pinned_at=pinned))
            print(t("cli.memory.done", entry=entity.entity_id))
            return

    return _with_library(args, _run)


def _with(entity, **changes):
    from dataclasses import replace

    return replace(entity, **changes)


def _person_or_error(backend, cid: str, who: str):
    from aris.memory.tools import resolve_person

    entity, error = resolve_person(backend, cid, who)
    if entity is None:
        print(error or t("cli.memory.not_found"))
    return entity


# ------------------------------------------------------------------ 笔记


def _cmd_notes(args: argparse.Namespace) -> int:
    """notes list / search / show / edit / remove(每角色独立 SQLite)。"""
    from aris.memory import notes

    cid = _cid(args)
    if not cid:
        print(t("cli.memory.need_cid"))
        return 2
    action = args.notes_command
    if action == "list":
        for note in notes.note_search(cid)["notes"]:
            title = (note["content"].splitlines() or [""])[0]
            print(f"{note['note_id']}  {title}")
        return 0
    if action == "search":
        for note in notes.note_search(cid, args.query)["notes"]:
            title = (note["content"].splitlines() or [""])[0]
            print(f"{note['note_id']}  {title}")
        return 0
    if action == "show":
        result = notes.note_read(cid, args.note_id, include_time=True)
        print(result.get("error") or result["note"]["content"])
        return 0 if result.get("ok") else 1
    if action == "edit":
        text = args.content
        if text is None:
            text = input(t("cli.memory.note_input"))
        result = notes.note_write(cid, text, args.note_id or None)
        print(result.get("error") or result.get("note_id"))
        return 0 if result.get("ok") else 1
    if action == "remove":
        result = notes.note_delete(cid, args.note_id)
        print(result.get("error") or t("cli.memory.done", entry=args.note_id))
        return 0 if result.get("ok") else 1
    return 2


# ------------------------------------------------------------------ 时间轴 / 迁移


def _cmd_timeline(args: argparse.Namespace) -> int:
    from aris.core import call

    cid = _need_cid(args)
    if not cid:
        return 2
    if args.recompute:
        print(call("memory.timeline.recompute", cid))
        return 0
    for item in call("memory.timeline.conversations", cid) or []:
        print(
            f"{item['started_at']} ~ {item['ended_at']}  "
            f"messages={item['message_count']}  {item['conversation_id']}"
        )
    return 0


def _cmd_migrate(args: argparse.Namespace) -> int:
    """把一个(或全部)记忆库结构升到最新。"""
    from aris.core import call
    from aris.memory.library import upgrade
    from aris.memory.library.layout import locate
    from aris.memory.library.meta import BACKEND_FULL, BACKEND_LITE
    from aris.memory.library.registry import open_library
    from aris.memory.migrations import MigrationContext

    libraries = (
        [args.library]
        if args.library
        else [item["library_id"] for item in call("memory.libraries") or []]
    )
    if not libraries:
        print(t("cli.memory.empty"))
        return 0
    for library in libraries:
        with call("store.connect") as conn, open_library(library, conn=conn) as backend:
            if backend is None:
                print(t("cli.memory.library_missing"))
                continue
            if backend.backend == BACKEND_LITE:
                ctx = MigrationContext(backend=BACKEND_LITE, embedding_dim=0)
                applied = upgrade.run(backend._conn, ctx)
                backend._conn.commit()
            else:
                dim = int(
                    backend._conn.execute(
                        f'SELECT embedding_dim FROM "{locate(library).schema}".memory_library'
                    ).fetchone()[0]
                    or 0
                )
                ctx = MigrationContext(
                    backend=BACKEND_FULL, embedding_dim=dim, schema=locate(library).schema
                )
                applied = upgrade.run(conn, ctx)
                conn.commit()
        print(f"{library}: {len(applied)} applied")
    return 0


# ------------------------------------------------------------------ 运维(已有)


def _cmd_maintenance(args: argparse.Namespace) -> int:
    """rebuild-vectors / convert / cleanup-vectors / retired / snapshot…。"""
    from aris.core import call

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
        if action == "snapshot":
            if not library:
                print(t("cli.memory.need_library"))
                return 2
            info = call("backup.snapshot", library, notes=args.notes or "")
            print(t("cli.memory.snapshot_done", path=info["path"], size=info["size_bytes"]))
            return 0
        if action == "snapshots":
            for item in call("backup.snapshots", library or None) or []:
                head = f"{item['created_at']}  {item['backend']:4s}"
                print(f"{head} {item['size_bytes']:10d}  {item['path']}")
            return 0
        if action == "snapshot-restore":
            print(t("cli.memory.convert_warning"))
            if not _confirm(yes=args.yes):
                return 1
            print(call("backup.restore_snapshot", library, args.package))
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
    if action == "timeline":
        return _cmd_timeline(args)
    if action == "migrate":
        return _cmd_migrate(args)
    print(t("cli.memory.unknown", action=action or ""))
    return 2


__all__ = ["_cmd_memory"]
