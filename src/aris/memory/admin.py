"""记忆库的管理面：CLI 与 WebUI 共用的一套读写操作（S10 T17 / T18）。

这一层只做**业务动作**，不打印、不解析 argparse、不拼 HTML：

- 每个函数自己按 `library_id` 打开库（`store.connect` + `open_library`），写完统一提交；
- 返回值是普通 dict / list，前端与 CLI 各自决定怎么显示；
- 语义与 `MEMORY.md` §15 一致：页面不触发 LLM，检索/命中规则沿用记忆本体。

`cid` 一律显式传（防静默串号）；库不存在时抛 `LookupError`，由调用方降级。
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from aris.core.bus.backup import restore_snapshot as bus_backup_restore_snapshot
from aris.core.bus.backup import snapshot as bus_backup_snapshot
from aris.core.bus.backup import snapshots as bus_backup_snapshots
from aris.core.bus.memory import library_location as bus_memory_library_location
from aris.core.bus.memory.libraries import list as bus_memory_libraries_list
from aris.core.bus.store import connect as bus_store_connect

from .backends.base import EntityRow, FactRow, MemoryBackend
from .decay import entry_w_eff
from .library.registry import open_library
from .recall.inject import SLOT_LABELS

VISIBILITIES = ("normal", "private", "sealed", "hidden")


# ------------------------------------------------------------------ 打开 / 提交


@contextmanager
def _library(library_id: str) -> Iterator[tuple[MemoryBackend, Any]]:
    """打开一个已初始化的库；不存在 / 未初始化 → `LookupError`。

    lite 库先不连 PG 探测：只用 lite 的用户不该因为数据库没起就用不了界面
    （`layout.py` 的打开顺序本来就是先 lite 文件、再 PG schema）。
    """
    from .library.discovery import discover
    from .library.meta import BACKEND_LITE

    found = discover(library_id, conn=None)
    if found.initialized and found.backend == BACKEND_LITE:
        with open_library(library_id, conn=None) as backend:
            if backend is None:
                raise LookupError(f"记忆库不存在或未初始化：{library_id}")
            yield backend, None
        return
    with ExitStack() as stack:
        conn = stack.enter_context(bus_store_connect())
        backend = stack.enter_context(open_library(library_id, conn=conn))
        if backend is None:
            raise LookupError(f"记忆库不存在或未初始化：{library_id}")
        yield backend, conn


def _commit(backend: MemoryBackend, conn: Any) -> None:
    """写操作统一提交（lite 自持连接，full 用 store 的连接）。"""
    from .backends.lite import LiteBackend

    if isinstance(backend, LiteBackend):
        backend._conn.commit()
    else:
        conn.commit()


# ------------------------------------------------------------------ 序列化


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _entry_dict(entry: Any, now: datetime) -> dict[str, Any]:
    """条目 → 模板 / 终端都能吃的普通字典（含惰性算出的 `w_eff`）。"""
    return {
        "entry_id": entry.entry_id,
        "cid": entry.cid,
        "kind": entry.kind,
        "preset": entry.preset,
        "weight": int(entry.weight),
        "w_eff": entry_w_eff(entry, now),
        "occurred_from": entry.occurred_from,
        "occurred_to": entry.occurred_to,
        "brief": entry.brief or "",
        "content": entry.content,
        "mood": entry.mood,
        "importance": entry.importance,
        "hit_count": int(entry.hit_count or 0),
        "last_reinforced_at": entry.last_reinforced_at,
        "pinned_at": entry.pinned_at,
        "visibility": entry.visibility,
        "stale": entry.stale,
        "session_id": entry.session_id,
        "source_ref": entry.source_ref or {},
        "deleted_at": entry.deleted_at,
    }


def _fact_dict(fact: FactRow) -> dict[str, Any]:
    return {
        "fact_id": fact.fact_id,
        "subject_id": fact.subject_id,
        "predicate": fact.predicate,
        "object_entity_id": fact.object_entity_id,
        "object_literal": fact.object_literal,
        "value": fact.object_literal or fact.object_entity_id or "",
        "confidence": fact.confidence,
        "source_kind": fact.source_kind,
        "status": fact.status,
        "updated_by": fact.updated_by,
        "confirm_count": fact.confirm_count,
        "valid_from": fact.valid_from,
        "last_reinforced_at": fact.last_reinforced_at,
    }


def _slot_dicts(backend: MemoryBackend, cid: str, entity: EntityRow) -> list[dict[str, Any]]:
    """槽位段：与注入同一套标签；带上 fact_id / predicate 供页面就地编辑。"""
    facts = backend.active_facts(cid, subject_id=entity.entity_id)
    single = {"name", "called_as", "birthday", "lives_in", "works_at"}
    picked: dict[str, FactRow] = {}
    for fact in facts:
        if fact.predicate in single:
            current = picked.get(fact.predicate)
            if current is None or (fact.confidence, fact.last_reinforced_at or fact.valid_from) > (
                current.confidence,
                current.last_reinforced_at or current.valid_from,
            ):
                picked[fact.predicate] = fact
    slots: list[dict[str, Any]] = []
    for predicate, fact in picked.items():
        label = "称呼" if predicate == "name" else SLOT_LABELS.get(predicate)
        value = fact.object_literal or fact.object_entity_id or ""
        if label and value:
            slots.append(
                {
                    "label": label,
                    "value": value,
                    "predicate": predicate,
                    "fact_id": fact.fact_id,
                    "source_kind": fact.source_kind,
                }
            )
    multi = [
        fact for fact in facts if fact.predicate in SLOT_LABELS and fact.predicate not in single
    ]
    multi.sort(key=lambda f: (f.confidence, f.last_reinforced_at or f.valid_from), reverse=True)
    seen: set[tuple[str, str]] = set()
    for fact in multi:
        label = SLOT_LABELS[fact.predicate]
        value = fact.object_literal or fact.object_entity_id or ""
        if not value or (label, value) in seen:
            continue
        seen.add((label, value))
        slots.append(
            {
                "label": label,
                "value": value,
                "predicate": fact.predicate,
                "fact_id": fact.fact_id,
                "source_kind": fact.source_kind,
            }
        )
    return slots


def _person_dict(backend: MemoryBackend, cid: str, entity: EntityRow) -> dict[str, Any]:
    facts = backend.active_facts(cid, subject_id=entity.entity_id)
    return {
        "entity_id": entity.entity_id,
        "name": entity.name,
        "type": entity.type,
        "aliases": list(entity.aliases),
        "importance": entity.importance,
        "importance_source": entity.importance_source,
        "is_owner": entity.is_owner,
        "pinned_at": entity.pinned_at,
        "impression": entity.impression or "",
        "last_seen": entity.last_seen,
        "first_seen": entity.first_seen,
        "slots": _slot_dicts(backend, cid, entity),
        "facts": [_fact_dict(fact) for fact in facts],
    }


# ------------------------------------------------------------------ 条目


def list_entries(
    library_id: str,
    cid: str,
    *,
    kind: str = "",
    preset: str = "",
    visibility: str = "",
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int | None = 50,
) -> list[dict[str, Any]]:
    """按条件列条目（时间倒序；`w_eff` 由显示层惰性计算）。"""
    now = datetime.now(UTC)
    with _library(library_id) as (backend, _conn):
        entries = backend.fetch_entries(
            cid,
            kinds=(kind,) if kind else None,
            presets=(preset,) if preset else None,
            visibility=(visibility,) if visibility else None,
            since=since,
            until=until,
            limit=limit,
        )
        return [_entry_dict(entry, now) for entry in entries]


def get_entry(library_id: str, cid: str, entry_id: str) -> dict[str, Any] | None:
    """取一条条目的全文与来源。"""
    now = datetime.now(UTC)
    with _library(library_id) as (backend, _conn):
        entry = backend.get_entry(cid, entry_id)
        return _entry_dict(entry, now) if entry is not None else None


def search_entries(
    library_id: str, cid: str, query: str, *, scope: str = "refined", limit: int = 10
) -> list[dict[str, Any]]:
    """检索（refined = 事件/总结，raw = 原文块）；结果不改权重、不写命中。"""
    from .recall.query import embed_query
    from .recall.retrieve import retrieve

    with _library(library_id) as (backend, _conn):
        items = retrieve(
            backend, cid, query, scope=scope, limit=limit, query_vector=embed_query(query)
        )
        return [
            {
                "item_id": item.item_id,
                "kind": item.kind,
                "content": item.content,
                "occurred_from": item.occurred_from,
                "occurred_to": item.occurred_to,
                "sim": item.sim,
                "w_eff": item.w_eff,
                "weight": item.weight,
                "route": item.route,
                "session_id": item.session_id,
                "source_ref": item.source_ref,
            }
            for item in items
        ]


def recall_entries(library_id: str, cid: str, *, limit: int = 2) -> list[dict[str, Any]]:
    """加权随机想起几条（只读，不写库）。"""
    now = datetime.now(UTC)
    with _library(library_id) as (backend, _conn):
        entries = backend.fetch_entries(cid, kinds=("event",), limit=500)
        pool = [(entry, entry_w_eff(entry, now)) for entry in entries]
        pool = [(entry, weight) for entry, weight in pool if weight >= 8]
        if not pool:
            return []
        picked = random.choices(
            [entry for entry, _ in pool],
            weights=[weight for _, weight in pool],
            k=min(limit, len(pool)),
        )
        return [_entry_dict(entry, now) for entry in picked]


def patch_entry(
    library_id: str,
    cid: str,
    entry_id: str,
    action: str,
    *,
    weight: int | None = None,
    visibility: str | None = None,
) -> dict[str, Any]:
    """单条目操作：set-weight / mark-important / pin / unpin / visibility / purge。"""
    with _library(library_id) as (backend, conn):
        entry = backend.get_entry(cid, entry_id)
        if entry is None:
            raise LookupError(f"记忆条目不存在：{entry_id}")
        if action == "set-weight":
            value = int(weight or 0)
            if not 1 <= value <= 2048:
                raise ValueError("权重必须在 1~2048")
            backend.patch_entry(cid, entry_id, weight=value)
        elif action == "mark-important":
            backend.patch_entry(cid, entry_id, preset="core", weight=2048, importance=1.0)
        elif action == "pin":
            backend.patch_entry(cid, entry_id, pinned_at=datetime.now(UTC))
        elif action == "unpin":
            backend.patch_entry(cid, entry_id, pinned_at=None)
        elif action == "visibility":
            if visibility not in VISIBILITIES:
                raise ValueError(f"未知可见性：{visibility}")
            backend.patch_entry(cid, entry_id, visibility=visibility)
        elif action == "purge":
            backend.hard_delete_entry(cid, entry_id)
        else:
            raise ValueError(f"未知操作：{action}")
        _commit(backend, conn)
        return {"ok": True, "entry_id": entry_id, "action": action}


def statistics(library_id: str, cid: str) -> dict[str, Any]:
    """统计（`MEMORY.md` §15 四项）：kind/preset 分布、w_eff、近 7 天新增、命中分布。"""
    now = datetime.now(UTC)
    with _library(library_id) as (backend, _conn):
        entries = backend.fetch_entries(cid, limit=None)
    scored = [(entry, entry_w_eff(entry, now)) for entry in entries]
    weights = [weight for _, weight in scored]
    week_ago = now - timedelta(days=7)
    recent = [entry for entry, _ in scored if entry.occurred_from >= week_ago]
    hits = [int(entry.hit_count or 0) for entry, _ in scored]
    buckets = {"0": 0, "1": 0, "2-4": 0, "5-9": 0, "10+": 0}
    for count in hits:
        if count == 0:
            buckets["0"] += 1
        elif count == 1:
            buckets["1"] += 1
        elif count < 5:
            buckets["2-4"] += 1
        elif count < 10:
            buckets["5-9"] += 1
        else:
            buckets["10+"] += 1
    top = sorted(zip(entries, hits, strict=True), key=lambda pair: pair[1], reverse=True)[:5]
    return {
        "total": len(entries),
        "by_kind": dict(Counter(entry.kind for entry in entries)),
        "by_preset": dict(Counter(entry.preset for entry in entries)),
        "avg_w_eff": (sum(weights) / len(weights)) if weights else 0.0,
        "max_w_eff": max(weights) if weights else 0.0,
        "new_7d": len(recent),
        "hit_entries": sum(1 for count in hits if count),
        "hit_total": sum(hits),
        "hit_buckets": buckets,
        "hit_top": [
            {
                "entry_id": entry.entry_id,
                "kind": entry.kind,
                "hits": count,
                "text": (entry.brief or entry.content)[:60],
            }
            for entry, count in top
        ],
    }


# ------------------------------------------------------------------ 人物 / 事实


def list_people(
    library_id: str, cid: str, *, with_card_only: bool = True, query: str = ""
) -> list[dict[str, Any]]:
    """人物卡列表（默认只有卡的实体，按重要度降序）。"""
    with _library(library_id) as (backend, _conn):
        entities = backend.list_entities(cid, with_card_only=with_card_only)
        people = [_person_dict(backend, cid, entity) for entity in entities]
    if query.strip():
        needle = query.strip().lower()
        people = [
            person
            for person in people
            if needle in person["name"].lower()
            or any(needle in alias.lower() for alias in person["aliases"])
            or any(needle in slot["value"].lower() for slot in person["slots"])
        ]
    return people


def _resolve_person(backend: MemoryBackend, cid: str, who: str) -> EntityRow:
    from .tools import resolve_person

    entity, error = resolve_person(backend, cid, who)
    if entity is None:
        raise LookupError(error or f"没有找到人物：{who}")
    return entity


def get_person(library_id: str, cid: str, who: str) -> dict[str, Any]:
    """按 entity_id 或唯一名字取一张人物卡（不存在 → LookupError）。"""
    with _library(library_id) as (backend, _conn):
        entity = _resolve_person(backend, cid, who)
        return _person_dict(backend, cid, entity)


def list_facts(library_id: str, cid: str, entity: str = "") -> list[dict[str, Any]]:
    """列出生效中的事实（可按主体过滤）。"""
    with _library(library_id) as (backend, _conn):
        facts = backend.active_facts(cid, subject_id=entity or None)
        return [_fact_dict(fact) for fact in facts]


def merge_people(library_id: str, cid: str, canonical: str, others: list[str]) -> dict[str, Any]:
    """把 others 合并进 canonical（身份 / 事实 / 事件关联改绑）。"""
    from .facts.entities import merge_entities

    with _library(library_id) as (backend, conn):
        stats = merge_entities(backend, cid, canonical, others)
        _commit(backend, conn)
        return {
            "ok": True,
            "merged": stats.merged,
            "identities": stats.identities,
            "facts": stats.facts,
            "links": stats.links,
        }


def rename_person(library_id: str, cid: str, who: str, name: str) -> dict[str, Any]:
    """给实体改名（旧名进别名，避免匹配断掉）。"""
    clean = name.strip()
    if not clean:
        raise ValueError("名字不能为空")
    with _library(library_id) as (backend, conn):
        entity = _resolve_person(backend, cid, who)
        aliases = list(entity.aliases)
        if entity.name and entity.name != clean and entity.name not in aliases:
            aliases.append(entity.name)
        backend.upsert_entity(replace(entity, name=clean, aliases=aliases))
        _commit(backend, conn)
        return {"ok": True, "entity_id": entity.entity_id, "name": clean}


def set_impression(library_id: str, cid: str, who: str, text: str) -> dict[str, Any]:
    """改自由段印象（≤150 字，超限拒绝不截断）。"""
    from .tools import update_impression

    with _library(library_id) as (backend, conn):
        result = update_impression(backend, cid, who, text)
        _commit(backend, conn)
    if not result.get("ok"):
        raise ValueError(result.get("error") or "印象更新失败")
    return result


def set_owner(library_id: str, cid: str, who: str | None) -> dict[str, Any]:
    """设 / 取消归属人（同一 cid 旧归属先清，再设新的）。"""
    with _library(library_id) as (backend, conn):
        target = _resolve_person(backend, cid, who) if who else None
        for entity in backend.list_entities(cid):
            if entity.is_owner and (target is None or entity.entity_id != target.entity_id):
                backend.upsert_entity(replace(entity, is_owner=False))
        if target is not None:
            backend.upsert_entity(replace(target, is_owner=True))
        _commit(backend, conn)
        return {"ok": True, "entity_id": target.entity_id if target else None}


def set_importance(library_id: str, cid: str, who: str, value: int) -> dict[str, Any]:
    """改人物重要度（0~100）。"""
    from .tools import set_importance as _set

    with _library(library_id) as (backend, conn):
        result = _set(backend, cid, who, value)
        _commit(backend, conn)
    if not result.get("ok"):
        raise ValueError(result.get("error") or "重要度更新失败")
    return result


def pin_person(library_id: str, cid: str, who: str, pinned: bool = True) -> dict[str, Any]:
    """固定 / 取消固定一张人物卡。"""
    with _library(library_id) as (backend, conn):
        entity = _resolve_person(backend, cid, who)
        backend.upsert_entity(replace(entity, pinned_at=datetime.now(UTC) if pinned else None))
        _commit(backend, conn)
        return {"ok": True, "entity_id": entity.entity_id, "pinned": pinned}


_UPDATABLE_FACT = (
    "predicate",
    "object_entity_id",
    "object_literal",
    "confidence",
    "status",
    "evidence",
    "valid_from",
    "valid_to",
    "valence",
)


def update_fact(library_id: str, cid: str, fact_id: str, **changes: Any) -> dict[str, Any]:
    """更正一条事实（新行 active + 旧行 superseded）。"""
    from .facts.writer import update_fact as _update

    clean = {key: value for key, value in changes.items() if key in _UPDATABLE_FACT}
    clean = {key: value for key, value in clean.items() if value not in (None, "")}
    if not clean:
        raise ValueError("没有要改的字段")
    with _library(library_id) as (backend, conn):
        new_id = _update(backend, cid, fact_id, updated_by="user", **clean)
        _commit(backend, conn)
        return {"ok": True, "old": fact_id, "new": new_id}


def remove_fact(library_id: str, cid: str, fact_id: str) -> dict[str, Any]:
    """撤回一条事实（标 superseded，保留历史）。"""
    with _library(library_id) as (backend, conn):
        count = backend.supersede_fact(cid, fact_id, when=datetime.now(UTC))
        _commit(backend, conn)
        return {"ok": bool(count), "fact_id": fact_id, "count": count}


# ------------------------------------------------------------------ 笔记


def notes_list(cid: str, query: str = "") -> list[dict[str, Any]]:
    """笔记列表（空 query = 按更新时间列最近；有 query = LIKE 子串）。"""
    from . import notes

    result = notes.note_search(cid, query or None, include_time=True)
    if not result.get("ok"):
        raise ValueError(result.get("error") or "笔记读取失败")
    return result["notes"]


def note_read(cid: str, note_id: str) -> dict[str, Any] | None:
    from . import notes

    result = notes.note_read(cid, note_id, include_time=True)
    return result["note"] if result.get("ok") else None


def note_write(cid: str, content: str, note_id: str | None = None) -> dict[str, Any]:
    from . import notes

    result = notes.note_write(cid, content, note_id)
    if not result.get("ok"):
        raise ValueError(result.get("error") or "笔记保存失败")
    return result


def note_delete(cid: str, note_id: str) -> dict[str, Any]:
    from . import notes

    result = notes.note_delete(cid, note_id)
    if not result.get("ok"):
        raise ValueError(result.get("error") or "笔记删除失败")
    return result


# ------------------------------------------------------------------ 库运维


def migrate(library_id: str | None = None) -> list[dict[str, Any]]:
    """把一个（或全部）记忆库结构升到最新；返回每个库应用了多少条。"""
    from .library import upgrade
    from .library.layout import locate
    from .library.meta import BACKEND_FULL, BACKEND_LITE
    from .migrations import MigrationContext

    libraries = (
        [library_id]
        if library_id
        else [str(item["library_id"]) for item in bus_memory_libraries_list() or []]
    )
    out: list[dict[str, Any]] = []
    for lib in libraries:
        with ExitStack() as stack:
            conn = stack.enter_context(bus_store_connect())
            backend = stack.enter_context(open_library(lib, conn=conn))
            if backend is None:
                out.append({"library_id": lib, "applied": 0, "error": "库不存在或未初始化"})
                continue
            if backend.backend == BACKEND_LITE:
                ctx = MigrationContext(backend=BACKEND_LITE, embedding_dim=0)
                applied = upgrade.run(backend._conn, ctx)
                backend._conn.commit()
            else:
                dim_row = conn.execute(
                    f'SELECT embedding_dim FROM "{locate(lib).schema}".memory_library'
                ).fetchone()
                assert dim_row is not None
                dim = int(dim_row[0] or 0)
                ctx = MigrationContext(
                    backend=BACKEND_FULL, embedding_dim=dim, schema=locate(lib).schema
                )
                applied = upgrade.run(conn, ctx)
                conn.commit()
        out.append({"library_id": lib, "applied": len(applied)})
    return out


def rebuild_vectors(library_id: str, progress: Any = None) -> dict[str, Any]:
    """换 embedding 影子重建（阻塞，需应用停写）。"""
    from .library.rebuild import rebuild_vectors as _rebuild

    with bus_store_connect() as conn:
        return _rebuild(conn, library_id, progress=progress)


def convert(library_id: str, to_backend: str) -> dict[str, Any]:
    """full ↔ lite 互转（阻塞式，先备份）。"""
    from .library.convert import convert_library

    with bus_store_connect() as conn:
        return convert_library(library_id, to_backend, conn=conn)


def snapshot(library_id: str, notes: str = "") -> dict[str, Any]:
    """库级快照（部分备份）。"""
    return bus_backup_snapshot(library_id, notes=notes)


def snapshots(library_id: str | None = None) -> list[dict[str, Any]]:
    return bus_backup_snapshots(library_id) or []


def restore_snapshot(library_id: str, package: str) -> dict[str, Any]:
    return bus_backup_restore_snapshot(library_id, package)


def cleanup_retired(days: int | None = None) -> dict[str, Any]:
    """清理过期的旧向量库。"""
    from .library.rebuild import cleanup_retired as _cleanup

    with bus_store_connect() as conn:
        dropped = _cleanup(conn, retention_days=days)
    return {"dropped": dropped, "count": len(dropped)}


def retired(library_id: str | None = None) -> list[dict[str, Any]]:
    """列出保留的旧向量库。"""
    from .library.rebuild import list_retired as _list

    with bus_store_connect() as conn:
        return _list(conn, library_id)


def owner_label() -> str:
    """归属人称谓（`memory.toml [inject] owner_label`，默认「主人」）。"""
    from .conf import get_memory_config

    return get_memory_config().inject.owner_label or "主人"


def library_overview() -> list[dict[str, Any]]:
    """库列表 + 物理位置（WebUI More 页用；PG 不可用时只显示 lite）。"""
    libraries = bus_memory_libraries_list() or []
    for item in libraries:
        try:
            item.update(bus_memory_library_location(str(item["library_id"])) or {})
        except Exception as exc:  # noqa: BLE001 —— 单个库定位失败不影响整页
            logger.debug(f"定位记忆库 {item.get('library_id')} 失败：{exc}")
    return libraries


__all__ = [
    "VISIBILITIES",
    "cleanup_retired",
    "convert",
    "get_entry",
    "get_person",
    "library_overview",
    "list_entries",
    "list_facts",
    "list_people",
    "merge_people",
    "migrate",
    "note_delete",
    "note_read",
    "note_write",
    "notes_list",
    "owner_label",
    "patch_entry",
    "pin_person",
    "rebuild_vectors",
    "recall_entries",
    "remove_fact",
    "rename_person",
    "restore_snapshot",
    "retired",
    "search_entries",
    "set_importance",
    "set_impression",
    "set_owner",
    "snapshot",
    "snapshots",
    "statistics",
    "update_fact",
]
