"""记忆管理页（S10 T18）：事件 / 人物 / 统计 / 笔记 / More。

路由只做薄展示与表单转发，读写一律经总线 `memory.*`（T17 已把同一套能力
收进 CLI；WebUI 不得多于 CLI）。页面**不触发 LLM**：

- 事件：筛选、详情、权重 / 标重要 / 钉住 / 可见性 / 硬删除、按条件批量；
- 人物：有卡的实体按重要度排序，低分折叠；印象 / 重要度 / 归属 / 固定 / 改名 / 合并 / 事实更正；
- 统计：kind/preset 分布、w_eff、近 7 天、命中分布；
- 笔记：每角色独立 SQLite，搜索 / 新建 / 编辑 / 删除；
- More：库概览、迁移、重建、互转、快照 / 恢复、旧库清理。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from loguru import logger

from aris.core.bus.character import list as bus_character_list
from aris.core.bus.memory import owner_label as bus_memory_owner_label
from aris.core.bus.memory.admin import cleanup as bus_memory_admin_cleanup
from aris.core.bus.memory.admin import convert as bus_memory_admin_convert
from aris.core.bus.memory.admin import migrate as bus_memory_admin_migrate
from aris.core.bus.memory.admin import overview as bus_memory_admin_overview
from aris.core.bus.memory.admin import rebuild as bus_memory_admin_rebuild
from aris.core.bus.memory.admin import restore as bus_memory_admin_restore
from aris.core.bus.memory.admin import retired as bus_memory_admin_retired
from aris.core.bus.memory.admin import snapshot as bus_memory_admin_snapshot
from aris.core.bus.memory.admin import snapshots as bus_memory_admin_snapshots
from aris.core.bus.memory.entries import get as bus_memory_entries_get
from aris.core.bus.memory.entries import list as bus_memory_entries_list
from aris.core.bus.memory.entries import patch as bus_memory_entries_patch
from aris.core.bus.memory.entries import search as bus_memory_entries_search
from aris.core.bus.memory.entries import stats as bus_memory_entries_stats
from aris.core.bus.memory.facts import remove as bus_memory_facts_remove
from aris.core.bus.memory.facts import update as bus_memory_facts_update
from aris.core.bus.memory.libraries import create as bus_memory_libraries_create
from aris.core.bus.memory.notes import delete as bus_memory_notes_delete
from aris.core.bus.memory.notes import list as bus_memory_notes_list
from aris.core.bus.memory.notes import read as bus_memory_notes_read
from aris.core.bus.memory.notes import write as bus_memory_notes_write
from aris.core.bus.memory.people import list as bus_memory_people_list

from ..templates import render

router = APIRouter()

TABS = ("events", "people", "statistics", "notes", "more")


# ------------------------------------------------------------------ 小工具


def _characters() -> list[dict]:
    if not bus_character_list.bound:
        return []
    try:
        return bus_character_list() or []
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"读取角色列表失败：{exc}")
        return []


def _pick(roles: list[dict], cid: str) -> dict | None:
    if not roles:
        return None
    if cid:
        for role in roles:
            if role.get("cid") == cid:
                return role
    return roles[0]


def _back(tab: str, cid: str, *, notice: str = "", error: str = "", **extra: str) -> str:
    params = {"character": cid, "tab": tab}
    if notice:
        params["notice"] = notice
    if error:
        params["error"] = error
    params.update({key: value for key, value in extra.items() if value})
    return "/memory?" + urlencode(params)


def _safe(contract: Any, *args: Any, default: Any = None, **kwargs: Any) -> Any:
    """调一个可选契约；模块没装 / 库没起 / 参数错都记 warning 后降级。"""
    if not contract.bound:
        return default
    try:
        return contract(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 —— 管理页宽容降级
        logger.warning(f"{contract.path} 失败：{type(exc).__name__}: {exc}")
        return default


def _error_text(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


# ------------------------------------------------------------------ 读


@router.get("/memory", response_class=HTMLResponse)
def memory_page(
    request: Request,
    character: str = "",
    tab: str = "events",
    kind: str = "",
    preset: str = "",
    q: str = "",
    entry: str = "",
    person: str = "",
    person_q: str = "",
    people_all: int = 0,
    note: str = "",
    note_q: str = "",
    sort: str = "recent",
    limit: int = 50,
    notice: str = "",
    error: str = "",
) -> HTMLResponse:
    """记忆页：左侧角色，右侧按 tab 取数（每块独立降级）。"""
    roles = _characters()
    role = _pick(roles, character)
    cid = role["cid"] if role else ""
    library = (role or {}).get("library_id") or ""
    tab = tab if tab in TABS else "events"
    context: dict = {
        "characters": roles,
        "character": role,
        "cid": cid,
        "library": library,
        "tab": tab,
        "notice": notice,
        "error": error,
        "enabled": bus_memory_entries_list.bound,
        "kinds": [],
        "presets": [],
    }
    if not roles:
        return render(request, "memory.html", context, active_page="memory")

    # 笔记与记忆库无关（每角色独立 SQLite），没有库也要能进
    if not library and tab != "notes":
        context["uninitialized"] = True
        return render(request, "memory.html", context, active_page="memory")
    if not context["enabled"]:
        context["disabled"] = True
        return render(request, "memory.html", context, active_page="memory")

    if tab == "events":
        rows = (
            _safe(
                bus_memory_entries_list,
                library,
                cid,
                kind=kind,
                preset=preset,
                limit=max(1, min(int(limit), 500)),
                default=[],
            )
            or []
        )
        if q:
            found = (
                _safe(
                    bus_memory_entries_search,
                    library,
                    cid,
                    q,
                    scope="refined",
                    limit=20,
                    default=[],
                )
                or []
            )
            ids = {item["item_id"] for item in found}
            rows = [row for row in rows if row["entry_id"] in ids] or [
                {
                    "entry_id": item["item_id"],
                    "kind": item["kind"],
                    "preset": "",
                    "weight": item.get("weight") or 0,
                    "w_eff": item.get("w_eff") or 0.0,
                    "occurred_from": item["occurred_from"],
                    "brief": "",
                    "content": item["content"],
                    "hit_count": 0,
                    "visibility": "",
                    "pinned_at": None,
                    "source_ref": item.get("source_ref") or {},
                    "mood": "",
                }
                for item in found
            ]
        if sort == "w_eff":
            rows.sort(key=lambda row: row["w_eff"], reverse=True)
        elif sort == "weight":
            rows.sort(key=lambda row: row["weight"], reverse=True)
        context.update(
            {
                "entries": rows,
                "kind": kind,
                "preset": preset,
                "q": q,
                "sort": sort,
                "limit": limit,
                "kinds": sorted({row["kind"] for row in rows}),
                "presets": sorted({row["preset"] for row in rows if row["preset"]}),
            }
        )
        if entry:
            context["entry"] = _safe(bus_memory_entries_get, library, cid, entry)
    elif tab == "people":
        people = (
            _safe(
                bus_memory_people_list,
                library,
                cid,
                with_card_only=not people_all,
                query=person_q,
                default=[],
            )
            or []
        )
        threshold = 20
        context.update(
            {
                "people": [p for p in people if p["importance"] >= threshold],
                "other_people": [p for p in people if p["importance"] < threshold],
                "person_q": person_q,
                "people_all": people_all,
                "person": person,
                "owner_label": _owner_label(),
            }
        )
    elif tab == "statistics":
        context["stats"] = _safe(bus_memory_entries_stats, library, cid)
    elif tab == "notes":
        notes = _safe(bus_memory_notes_list, cid, note_q, default=[]) or []
        context.update({"notes": notes, "note_q": note_q})
        if note:
            context["note"] = _safe(bus_memory_notes_read, cid, note)
    elif tab == "more":
        context["libraries"] = _safe(bus_memory_admin_overview, default=[]) or []
        context["snapshots"] = (
            _safe(bus_memory_admin_snapshots, library, default=[]) or [] if library else []
        )
        context["retired"] = (
            _safe(bus_memory_admin_retired, library, default=[]) or [] if library else []
        )
    return render(request, "memory.html", context, active_page="memory")


def _owner_label() -> str:
    """归属人称谓经总线取（webui 不直接 import 业务模块）。"""
    try:
        return bus_memory_owner_label() or "主人"
    except Exception:  # noqa: BLE001
        return "主人"


# ------------------------------------------------------------------ 写：事件


@router.post("/memory/entry")
def memory_entry(
    entry_id: str = Form(...),
    character: str = Form(""),
    action: str = Form(...),
    weight: str = Form(""),
    visibility: str = Form(""),
) -> RedirectResponse:
    """单条目操作（权重 / 标重要 / 钉住 / 可见性 / 硬删除）。"""
    try:
        library = _library_of(character)
        bus_memory_entries_patch(
            library,
            character,
            entry_id,
            action,
            weight=int(weight) if weight else None,
            visibility=visibility or None,
        )
        return RedirectResponse(
            _back("events", character, notice=f"已执行：{action}", entry=entry_id),
            status_code=303,
        )
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(
            _back("events", character, error=_error_text(exc), entry=entry_id),
            status_code=303,
        )


@router.post("/memory/batch")
def memory_batch(
    character: str = Form(...),
    action: str = Form(...),
    kind: str = Form(""),
    preset: str = Form(""),
    weight: str = Form(""),
    visibility: str = Form(""),
    confirm: str = Form(""),
) -> RedirectResponse:
    """按筛选条件批量操作（最多 500 条；前端二次确认）。"""
    if confirm != "yes":
        return RedirectResponse(
            _back("events", character, error="批量操作需要确认"), status_code=303
        )
    try:
        library = _library_of(character)
        rows = (
            bus_memory_entries_list(
                library,
                character,
                kind=kind,
                preset=preset,
                limit=500,
            )
            or []
        )
        done = 0
        for row in rows:
            bus_memory_entries_patch(
                library,
                character,
                str(row["entry_id"]),
                action,
                weight=int(weight) if weight else None,
                visibility=visibility or None,
            )
            done += 1
        return RedirectResponse(
            _back("events", character, notice=f"批量完成：{done} 条"), status_code=303
        )
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(_back("events", character, error=_error_text(exc)), status_code=303)


# ------------------------------------------------------------------ 写：人物 / 事实


@router.post("/memory/person")
def memory_person(
    character: str = Form(...),
    action: str = Form(...),
    who: str = Form(""),
    value: str = Form(""),
    other: str = Form(""),
) -> RedirectResponse:
    """人物卡操作：印象 / 重要度 / 归属 / 固定 / 改名 / 合并。"""
    from ...core.bus.memory import people as people_contract

    try:
        library = _library_of(character)
        if action == "impression":
            people_contract.impression(library, character, who, value)
        elif action == "importance":
            people_contract.importance(library, character, who, int(value))
        elif action == "owner":
            people_contract.owner(library, character, who or None)
        elif action == "pin":
            people_contract.pin(library, character, who, value != "0")
        elif action == "rename":
            people_contract.rename(library, character, who, value)
        elif action == "merge":
            people_contract.merge(library, character, who, [other])
        else:
            raise ValueError(f"未知操作：{action}")
        return RedirectResponse(
            _back("people", character, notice="人物卡已更新", person=who), status_code=303
        )
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(
            _back("people", character, error=_error_text(exc), person=who), status_code=303
        )


@router.post("/memory/fact")
def memory_fact(
    character: str = Form(...),
    action: str = Form(...),
    fact_id: str = Form(...),
    object_literal: str = Form(""),
    confidence: str = Form(""),
    status: str = Form(""),
) -> RedirectResponse:
    """事实更正 / 撤回（更正保留旧行历史）。"""
    try:
        library = _library_of(character)
        if action == "remove":
            bus_memory_facts_remove(library, character, fact_id)
        else:
            changes: dict = {}
            if object_literal:
                changes["object_literal"] = object_literal
            if confidence:
                changes["confidence"] = float(confidence)
            if status:
                changes["status"] = status
            bus_memory_facts_update(library, character, fact_id, **changes)
        return RedirectResponse(_back("people", character, notice="事实已更新"), status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(_back("people", character, error=_error_text(exc)), status_code=303)


# ------------------------------------------------------------------ 写：笔记


@router.post("/memory/note")
def memory_note(
    character: str = Form(...),
    action: str = Form(...),
    note_id: str = Form(""),
    content: str = Form(""),
) -> RedirectResponse:
    """笔记新建 / 更新 / 删除（每角色独立 SQLite）。"""
    try:
        if action == "delete":
            bus_memory_notes_delete(character, note_id)
            return RedirectResponse(_back("notes", character, notice="笔记已删除"), status_code=303)
        result = bus_memory_notes_write(character, content, note_id or None)
        return RedirectResponse(
            _back(
                "notes",
                character,
                notice="笔记已保存",
                note=str(result.get("note_id") or ""),
            ),
            status_code=303,
        )
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(
            _back("notes", character, error=_error_text(exc), note=note_id), status_code=303
        )


# ------------------------------------------------------------------ 写：库运维


@router.post("/memory/library")
def memory_library(
    character: str = Form(...),
    action: str = Form(...),
    library: str = Form(""),
    to_backend: str = Form(""),
    package: str = Form(""),
    notes: str = Form(""),
    days: str = Form(""),
    confirm: str = Form(""),
    library_name: str = Form(""),
    backend: str = Form("memory-lite"),
) -> RedirectResponse:
    """库级运维：迁移 / 重建 / 互转 / 快照 / 恢复 / 清理旧库。"""
    try:
        if action == "create":
            info = bus_memory_libraries_create(library_name, backend)
            return RedirectResponse(
                _back("more", character, notice=f"已创建记忆库：{info['library_id']}"),
                status_code=303,
            )
        target = library or _library_of(character)
        if action in ("convert", "restore", "rebuild") and confirm != "yes":
            raise ValueError("该操作需要确认")
        if action == "migrate":
            migrated = bus_memory_admin_migrate(target or None)
            text = f"已迁移 {len(migrated)} 个库"
        elif action == "rebuild":
            rebuilt = bus_memory_admin_rebuild(target)
            text = f"重建完成：维度 {rebuilt.get('dimension')}，旧库 {rebuilt.get('retired')}"
        elif action == "convert":
            converted = bus_memory_admin_convert(target, to_backend)
            text = f"互转完成：{converted.get('backend')}"
        elif action == "snapshot":
            snap = bus_memory_admin_snapshot(target, notes)
            text = f"快照完成：{snap.get('path')}"
        elif action == "restore":
            restored = bus_memory_admin_restore(target, package)
            text = f"快照恢复完成：{restored.get('library_id', target)}"
        elif action == "cleanup":
            cleaned = bus_memory_admin_cleanup(int(days) if days else None)
            text = f"清理了 {cleaned.get('count', 0)} 个旧库"
        else:
            raise ValueError(f"未知操作：{action}")
        return RedirectResponse(_back("more", character, notice=text), status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(_back("more", character, error=_error_text(exc)), status_code=303)


# ------------------------------------------------------------------ 内部


def _library_of(cid: str) -> str:
    """角色 → 记忆库 id；没绑定直接报错（页面会显示在错误条里）。"""
    role = _pick(_characters(), cid)
    library = (role or {}).get("library_id") or ""
    if not library:
        raise LookupError(f"角色 {cid} 未绑定记忆库")
    return library


__all__ = ["router"]
