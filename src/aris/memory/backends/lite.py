"""lite 后端：SQLite + FTS5（零外部依赖，给低配设备用）。

## 与 full 的一致与不同

**一致的**：逻辑 schema、工具面、内容语义、注入规则、衰减算法（`memory.decay` 是共用的纯函数）。
**不同的**：

| 项 | full | lite |
|---|---|---|
| 向量 | `vector(N)` + HNSW | **没有**（`search_chunks_by_vector` 抛 `NotImplementedError`） |
| 关键词 | `pg_trgm` / tsvector | **FTS5 + trigram** |
| 时间 | `timestamptz` | ISO8601 TEXT（见 `dialect.py`） |
| JSON | `jsonb` | TEXT |
| 衰减 | SQL 里算不了（无 `pow`） | **Python 侧算**（所以两套其实是同一条路） |

## FTS5 + trigram 的口径

- 中文按 3 字切分（`tokenize=trigram`），**能命中 3 字及以上的子串**；
- **短词（<3 字）回退 `LIKE`**：trigram 索引对 1~2 字无效，但短词查询量小、
  候选集已被 `cid` + 时间过滤到很小，全表 LIKE 在这个量级是可接受的（契约 §13）；
- 排序 = BM25（FTS5 自带）+ 调用方的权重排序，这里只给原始分数。
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loguru import logger

from . import dialect
from .base import (
    ChunkRow,
    ConversationRow,
    EntityRow,
    EntryRow,
    FactRow,
    MemoryBackend,
)
from .shared import (
    chunk_from_row,
    conversation_from_row,
    entity_from_row,
    entry_from_row,
    fact_from_row,
)

# FTS5 短词回退阈值：trigram 至少要 3 个字符才建 token
TRIGRAM_MIN_CHARS = 3


class LiteBackend(MemoryBackend):
    """SQLite 后端。一个文件就是一个库，`cid` 仍在行上（与 full 同构）。"""

    backend = "lite"

    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn = dialect.connect(path)

    # ------------------------------------------------------------ 生命周期

    def close(self) -> None:
        try:
            self._conn.close()
        except sqlite3.Error as exc:
            logger.warning(f"关闭 lite 记忆库失败（{self.path}）：{exc}")

    # ------------------------------------------------------------ 条目读写

    def insert_entries(self, entries: list[EntryRow]) -> list[str]:
        """批量插入条目。lite 没有 `gen_random_uuid()`，id 在这里生成。"""
        ids: list[str] = []
        for entry in entries:
            entry_id = entry.entry_id or str(uuid.uuid4())
            ids.append(entry_id)
            self._conn.execute(
                "INSERT INTO memory_entries (entry_id, cid, preset, kind, importance, mood,"
                " content, brief, occurred_from, occurred_from_tz, occurred_to,"
                " occurred_to_tz, weight, hit_count, last_reinforced_at,"
                " embedding_model, session_id, source_ref, schema_version, pinned_at,"
                " visibility, stale, meta, created_at, deleted_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    entry_id,
                    entry.cid,
                    entry.preset,
                    entry.kind,
                    entry.importance,
                    entry.mood,
                    entry.content,
                    entry.brief,
                    dialect.to_iso(entry.occurred_from),
                    entry.occurred_from_tz,
                    dialect.to_iso(entry.occurred_to),
                    entry.occurred_to_tz,
                    entry.weight,
                    entry.hit_count,
                    dialect.to_iso(entry.last_reinforced_at or entry.occurred_from),
                    None,  # lite 无向量，不记 embedding_model
                    entry.session_id,
                    dialect.to_json(entry.source_ref),
                    entry.schema_version,
                    dialect.to_iso(entry.pinned_at),
                    entry.visibility,
                    int(entry.stale),
                    dialect.to_json(entry.meta),
                    dialect.to_iso(entry.created_at or datetime.now(UTC)),
                    dialect.to_iso(entry.deleted_at),
                ),
            )
        return ids

    def fetch_entries(
        self,
        cid: str,
        *,
        kinds: tuple[str, ...] | None = None,
        presets: tuple[str, ...] | None = None,
        visibility: tuple[str, ...] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        include_deleted: bool = False,
        limit: int | None = None,
    ) -> list[EntryRow]:
        sql = ["SELECT * FROM memory_entries WHERE cid = ?"]
        params: list[Any] = [cid]
        if kinds:
            sql.append(f"AND kind IN ({_marks(len(kinds))})")
            params.extend(kinds)
        if presets:
            sql.append(f"AND preset IN ({_marks(len(presets))})")
            params.extend(presets)
        if visibility:
            sql.append(f"AND visibility IN ({_marks(len(visibility))})")
            params.extend(visibility)
        if since is not None:
            sql.append("AND occurred_from >= ?")
            params.append(dialect.to_iso(since))
        if until is not None:
            sql.append("AND occurred_from < ?")
            params.append(dialect.to_iso(until))
        if not include_deleted:
            sql.append("AND deleted_at IS NULL")
        sql.append("ORDER BY occurred_from DESC")
        if limit is not None:
            sql.append("LIMIT ?")
            params.append(int(limit))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [entry_from_row(dict(row)) for row in rows]

    def get_entry(self, cid: str, entry_id: str) -> EntryRow | None:
        row = self._conn.execute(
            "SELECT * FROM memory_entries WHERE cid = ? AND entry_id = ?", (cid, entry_id)
        ).fetchone()
        return entry_from_row(dict(row)) if row else None

    def patch_entry(self, cid: str, entry_id: str, /, **fields: Any) -> bool:
        """只改给定字段。位置参数用 `/` 隔离，避免与字段名 `entry_id` 冲突。"""
        allowed = {
            "preset",
            "weight",
            "visibility",
            "pinned_at",
            "stale",
            "importance",
            "meta",
            "content",
            "brief",
            "mood",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return False
        sets: list[str] = []
        params: list[Any] = []
        for key, value in updates.items():
            sets.append(f"{key} = ?")
            if key == "pinned_at":
                params.append(dialect.to_iso(value) if value else None)
            elif key == "meta":
                params.append(dialect.to_json(value))
            elif key == "stale":
                params.append(int(bool(value)))
            else:
                params.append(value)
        params.extend([cid, entry_id])
        cur = self._conn.execute(
            f"UPDATE memory_entries SET {', '.join(sets)} WHERE cid = ? AND entry_id = ?",
            params,
        )
        return (cur.rowcount or 0) > 0

    def soft_delete_entry(self, cid: str, entry_id: str, when: datetime) -> bool:
        cur = self._conn.execute(
            "UPDATE memory_entries SET deleted_at = ? WHERE cid = ? AND entry_id = ?",
            (dialect.to_iso(when), cid, entry_id),
        )
        return (cur.rowcount or 0) > 0

    def hard_delete_entry(self, cid: str, entry_id: str) -> bool:
        cur = self._conn.execute(
            "DELETE FROM memory_entries WHERE cid = ? AND entry_id = ?", (cid, entry_id)
        )
        return (cur.rowcount or 0) > 0

    def purge_extraction(self, cid: str, extract_key: str) -> int:
        """删上一次抽取的产物（重试幂等）；返回删掉的事件条数。

        SQLite 用 JSON1 的 `json_extract` 读 `source_ref`（stdlib 自带）；
        只删 `updated_by='extraction'` 的事实。
        """
        rows = self._conn.execute(
            "SELECT entry_id FROM memory_entries"
            " WHERE cid = ? AND json_extract(source_ref, '$.extract_key') = ?",
            (cid, extract_key),
        ).fetchall()
        ids = [row[0] for row in rows]
        if not ids:
            return 0
        marks = _marks(len(ids))
        self._conn.execute(
            f"DELETE FROM memory_facts WHERE cid = ? AND source_event_id IN ({marks})"
            " AND updated_by = 'extraction'",
            (cid, *ids),
        )
        self._conn.execute(
            f"DELETE FROM memory_event_entities WHERE event_id IN ({marks})", tuple(ids)
        )
        self._conn.execute(
            f"DELETE FROM memory_entries WHERE cid = ? AND entry_id IN ({marks})", (cid, *ids)
        )
        return len(ids)

    def link_event_entities(self, event_id: str, links: list[tuple[str, str]]) -> None:
        """写事件↔实体关联（重复的忽略）。"""
        for entity_id, role in links:
            self._conn.execute(
                "INSERT OR IGNORE INTO memory_event_entities (event_id, entity_id, role)"
                " VALUES (?, ?, ?)",
                (event_id, entity_id, role),
            )

    # ------------------------------------------------------------ 命中与晋升

    def record_hits(self, cid: str, entry_ids: list[str], hit_at: datetime) -> int:
        """记录真实命中：写 `memory_hits` + 累加 `hit_count` + 重置续命时钟。

        **`weight` 一个字都不改**——契约 §4.3：命中只续命，不改基准权重。
        """
        if not entry_ids:
            return 0
        day = hit_at.astimezone().date().isoformat()  # 自然日按**本地时区**切
        stamp = dialect.to_iso(hit_at)
        written = 0
        for entry_id in entry_ids:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO memory_hits (entry_id, cid, hit_on, hit_at)"
                " VALUES (?, ?, ?, ?)",
                (entry_id, cid, day, stamp),
            )
            if (cur.rowcount or 0) > 0:
                written += 1
            self._conn.execute(
                "UPDATE memory_entries SET hit_count = hit_count + 1, last_reinforced_at = ?"
                " WHERE cid = ? AND entry_id = ?",
                (stamp, cid, entry_id),
            )
        return written

    def distinct_hit_days(
        self, cid: str, entry_id: str, *, since: datetime, until: datetime
    ) -> int:
        """窗口内被命中的**不同自然日**数（晋升判定的输入）。"""
        row = self._conn.execute(
            "SELECT COUNT(DISTINCT hit_on) FROM memory_hits"
            " WHERE cid = ? AND entry_id = ? AND hit_at >= ? AND hit_at < ?",
            (cid, entry_id, dialect.to_iso(since), dialect.to_iso(until)),
        ).fetchone()
        return int(row[0]) if row else 0

    def promote_entry(self, cid: str, entry_id: str, *, preset: str, weight: int) -> bool:
        """晋升：改 `preset` 与基准 `weight`，**不动 `last_reinforced_at`**。"""
        cur = self._conn.execute(
            "UPDATE memory_entries SET preset = ?, weight = ? WHERE cid = ? AND entry_id = ?",
            (preset, weight, cid, entry_id),
        )
        return (cur.rowcount or 0) > 0

    # ------------------------------------------------------------ 实体与事实

    def upsert_entity(self, entity: EntityRow) -> str:
        """按 `entity_id` upsert 一个实体，返回 id。"""
        entity_id = entity.entity_id or str(uuid.uuid4())
        now = dialect.now_iso()
        self._conn.execute(
            "INSERT INTO memory_entities (entity_id, cid, type, name, aliases, is_owner,"
            " impression, importance, importance_source, pinned_at, first_seen, last_seen)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(entity_id) DO UPDATE SET"
            " name = excluded.name, aliases = excluded.aliases, is_owner = excluded.is_owner,"
            " impression = excluded.impression, importance = excluded.importance,"
            " importance_source = excluded.importance_source, pinned_at = excluded.pinned_at,"
            " last_seen = excluded.last_seen",
            (
                entity_id,
                entity.cid,
                entity.type,
                entity.name,
                dialect.to_json(entity.aliases),
                int(entity.is_owner),
                entity.impression,
                entity.importance,
                entity.importance_source,
                dialect.to_iso(entity.pinned_at),
                dialect.to_iso(entity.first_seen) or now,
                dialect.to_iso(entity.last_seen) or now,
            ),
        )
        return entity_id

    def get_entity(self, cid: str, entity_id: str) -> EntityRow | None:
        row = self._conn.execute(
            "SELECT * FROM memory_entities WHERE cid = ? AND entity_id = ?", (cid, entity_id)
        ).fetchone()
        return entity_from_row(dict(row)) if row else None

    def find_entities_by_name(
        self, cid: str, name: str, *, types: tuple[str, ...] | None = None, limit: int = 5
    ) -> list[EntityRow]:
        """按名字 / 别名精确匹配（归一化后）。

        lite 没有向量，**这是唯一的实体匹配手段**——所以契约把 `aliases` 定为抽取硬要求
        （§13：不给就别指望能认出同一个人）。
        """
        normalized = _normalize(name)
        sql = ["SELECT * FROM memory_entities WHERE cid = ? AND lower(name) = ?"]
        params: list[Any] = [cid, normalized]
        # 别名存在 JSON 数组里：lite 没有 JSONB 操作符，用 LIKE 粗筛 + Python 精筛
        alias_sql = "SELECT * FROM memory_entities WHERE cid = ? AND aliases LIKE ?"
        alias_params: list[Any] = [cid, f'%"{name}"%']
        if types:
            sql.append(f"AND type IN ({_marks(len(types))})")
            params.extend(types)
            alias_sql += f" AND type IN ({_marks(len(types))})"
            alias_params.extend(types)
        rows = [dict(r) for r in self._conn.execute(" ".join(sql), params).fetchall()]
        seen = {r["entity_id"] for r in rows}
        for raw in self._conn.execute(alias_sql, alias_params).fetchall():
            candidate = dict(raw)
            if candidate["entity_id"] in seen:
                continue
            aliases = [str(a).lower() for a in dialect.from_json(candidate.get("aliases"), [])]
            if normalized in aliases:
                rows.append(candidate)
                seen.add(candidate["entity_id"])
        return [entity_from_row(r) for r in rows[:limit]]

    def list_entities(
        self,
        cid: str,
        *,
        with_card_only: bool = False,
        min_importance: int | None = None,
        limit: int | None = None,
    ) -> list[EntityRow]:
        """列实体。`with_card_only=True` 只返回**有卡**的实体。

        「有卡」= 有事实 或 有直接对话（`memory_identities` 里有记录）——
        **现算，不存字段**（契约 §5.4，存了会漂移）。
        """
        sql = ["SELECT e.* FROM memory_entities e WHERE e.cid = ?"]
        params: list[Any] = [cid]
        if with_card_only:
            sql.append(
                "AND (EXISTS (SELECT 1 FROM memory_facts f"
                " WHERE f.cid = e.cid AND f.subject_id = e.entity_id AND f.status = 'active')"
                " OR EXISTS (SELECT 1 FROM memory_identities i"
                " WHERE i.cid = e.cid AND i.entity_id = e.entity_id))"
            )
        if min_importance is not None:
            sql.append("AND e.importance >= ?")
            params.append(int(min_importance))
        sql.append("ORDER BY e.importance DESC, e.last_seen DESC")
        if limit is not None:
            sql.append("LIMIT ?")
            params.append(int(limit))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [entity_from_row(dict(row)) for row in rows]

    def insert_fact(self, fact: FactRow) -> str:
        """插入一条事实，返回 `fact_id`。

        **`valid_to` 只在这个值真的来自抽取时才写**——绝不拿 `now()` 冒充现实失效时间
        （契约 §5.1 的双时态硬约束）。
        """
        fact_id = fact.fact_id or str(uuid.uuid4())
        self._conn.execute(
            "INSERT INTO memory_facts (fact_id, cid, subject_id, predicate, object_entity_id,"
            " object_literal, confidence, source_kind, evidence, source_event_id, updated_by,"
            " valence, status, weight, confirm_count, last_reinforced_at, valid_from,"
            " valid_to, superseded_at, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                fact_id,
                fact.cid,
                fact.subject_id,
                fact.predicate,
                fact.object_entity_id,
                fact.object_literal,
                fact.confidence,
                fact.source_kind,
                fact.evidence,
                fact.source_event_id,
                fact.updated_by,
                fact.valence,
                fact.status,
                fact.weight,
                fact.confirm_count,
                dialect.to_iso(fact.last_reinforced_at or fact.valid_from),
                dialect.to_iso(fact.valid_from),
                dialect.to_iso(fact.valid_to),
                dialect.to_iso(fact.superseded_at),
                dialect.to_iso(fact.created_at or datetime.now(UTC)),
            ),
        )
        return fact_id

    def active_facts(
        self,
        cid: str,
        *,
        subject_id: str | None = None,
        predicates: tuple[str, ...] | None = None,
        limit: int | None = None,
    ) -> list[FactRow]:
        """取生效中的事实：`status=active` 且未过现实失效时间。"""
        now = dialect.now_iso()
        sql = [
            "SELECT * FROM memory_facts WHERE cid = ? AND status = 'active'"
            " AND (valid_to IS NULL OR valid_to > ?)"
        ]
        params: list[Any] = [cid, now]
        if subject_id is not None:
            sql.append("AND subject_id = ?")
            params.append(subject_id)
        if predicates:
            sql.append(f"AND predicate IN ({_marks(len(predicates))})")
            params.extend(predicates)
        sql.append("ORDER BY last_reinforced_at DESC")
        if limit is not None:
            sql.append("LIMIT ?")
            params.append(int(limit))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [fact_from_row(dict(row)) for row in rows]

    def supersede_fact(self, cid: str, fact_id: str, *, when: datetime) -> int:
        """把事实标 `superseded` + `superseded_at`。**不填 `valid_to`**。"""
        cur = self._conn.execute(
            "UPDATE memory_facts SET status = 'superseded', superseded_at = ?"
            " WHERE cid = ? AND fact_id = ?",
            (dialect.to_iso(when), cid, fact_id),
        )
        return cur.rowcount or 0

    def get_fact(self, cid: str, fact_id: str) -> FactRow | None:
        row = self._conn.execute(
            "SELECT * FROM memory_facts WHERE cid = ? AND fact_id = ?", (cid, fact_id)
        ).fetchone()
        return fact_from_row(dict(row)) if row else None

    def confirm_fact(self, cid: str, fact_id: str, *, when: datetime) -> bool:
        cur = self._conn.execute(
            "UPDATE memory_facts SET confirm_count = confirm_count + 1, last_reinforced_at = ?"
            " WHERE cid = ? AND fact_id = ?",
            (dialect.to_iso(when), cid, fact_id),
        )
        return (cur.rowcount or 0) > 0

    def reassign_facts(self, cid: str, from_entity: str, to_entity: str) -> int:
        first = self._conn.execute(
            "UPDATE memory_facts SET subject_id = ? WHERE cid = ? AND subject_id = ?",
            (to_entity, cid, from_entity),
        )
        second = self._conn.execute(
            "UPDATE memory_facts SET object_entity_id = ? WHERE cid = ? AND object_entity_id = ?",
            (to_entity, cid, from_entity),
        )
        return (first.rowcount or 0) + (second.rowcount or 0)

    def reassign_identities(self, cid: str, from_entity: str, to_entity: str) -> int:
        cur = self._conn.execute(
            "UPDATE memory_identities SET entity_id = ? WHERE cid = ? AND entity_id = ?",
            (to_entity, cid, from_entity),
        )
        return cur.rowcount or 0

    def reassign_event_entities(self, from_entity: str, to_entity: str) -> int:
        inserted = self._conn.execute(
            "INSERT OR IGNORE INTO memory_event_entities (event_id, entity_id, role)"
            " SELECT event_id, ?, role FROM memory_event_entities WHERE entity_id = ?",
            (to_entity, from_entity),
        )
        self._conn.execute("DELETE FROM memory_event_entities WHERE entity_id = ?", (from_entity,))
        return inserted.rowcount or 0

    def delete_entity(self, cid: str, entity_id: str) -> bool:
        cur = self._conn.execute(
            "DELETE FROM memory_entities WHERE cid = ? AND entity_id = ?", (cid, entity_id)
        )
        return (cur.rowcount or 0) > 0

    def list_identities(self, cid: str, entity_id: str | None = None) -> list[dict[str, Any]]:
        sql = (
            "SELECT platform, account_id, user_id, nickname, nickname_history,"
            " first_seen, last_seen"
            " FROM memory_identities WHERE cid = ?"
        )
        params: list[Any] = [cid]
        if entity_id is not None:
            sql += " AND entity_id = ?"
            params.append(entity_id)
        sql += " ORDER BY last_seen DESC"
        return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    # ------------------------------------------------------------ 语义块

    def insert_chunks(self, chunks: list[ChunkRow]) -> list[str]:
        """批量插入语义块。lite 不存向量，**不切块向量化**——但块本身照样存。"""
        ids: list[str] = []
        for chunk in chunks:
            chunk_id = chunk.chunk_id or str(uuid.uuid4())
            ids.append(chunk_id)
            self._conn.execute(
                "INSERT OR IGNORE INTO memory_chunks (chunk_id, cid, session_id, content,"
                " source_ref, message_from, message_to, message_count, embedding_model,"
                " created_at, deleted_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    chunk_id,
                    chunk.cid,
                    chunk.session_id,
                    chunk.content,
                    dialect.to_json(chunk.source_ref),
                    dialect.to_iso(chunk.message_from),
                    dialect.to_iso(chunk.message_to),
                    chunk.message_count,
                    None,
                    dialect.to_iso(chunk.created_at or datetime.now(UTC)),
                    None,
                ),
            )
        return ids

    def search_entries_by_vector(
        self,
        cid: str,
        vector: list[float],
        *,
        kinds: tuple[str, ...] | None = None,
        limit: int = 10,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[EntryRow, float]]:
        """lite 没有向量列，entries 向量检索同样抛 `NotImplementedError`（检索层退回关键词）。"""
        raise NotImplementedError("lite 后端没有向量检索；请走关键词通路")

    def search_entries_by_keyword(
        self,
        cid: str,
        query: str,
        *,
        kinds: tuple[str, ...] | None = None,
        limit: int = 10,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[EntryRow, float]]:
        """条目关键词检索：FTS5 trigram（迁移 009 建的 entries FTS），短词回退 LIKE。"""
        cleaned = query.strip()
        if not cleaned:
            return []
        if len(cleaned) < TRIGRAM_MIN_CHARS:
            return self._search_entries_like(
                cid, cleaned, kinds=kinds, limit=limit, since=since, until=until
            )
        try:
            sql = [
                "SELECT e.*, bm25(memory_entries_fts) AS score"
                " FROM memory_entries_fts f"
                " JOIN memory_entries e ON e.entry_id = f.entry_id"
                " WHERE memory_entries_fts MATCH ? AND e.cid = ? AND e.deleted_at IS NULL"
            ]
            params: list[Any] = [f'"{cleaned}"', cid]
            if kinds:
                sql.append(f"AND e.kind IN ({_marks(len(kinds))})")
                params.extend(kinds)
            if since is not None:
                sql.append("AND e.occurred_from >= ?")
                params.append(dialect.to_iso(since))
            if until is not None:
                sql.append("AND e.occurred_from < ?")
                params.append(dialect.to_iso(until))
            sql.append("ORDER BY score LIMIT ?")
            params.append(int(limit))
            rows = self._conn.execute(" ".join(sql), params).fetchall()
        except sqlite3.OperationalError as exc:
            logger.warning(f"entries FTS5 检索失败，退回 LIKE（{exc}）")
            return self._search_entries_like(
                cid, cleaned, kinds=kinds, limit=limit, since=since, until=until
            )
        return [
            (
                entry_from_row({k: v for k, v in dict(r).items() if k != "score"}),
                abs(float(r["score"])),
            )
            for r in rows
        ]

    def _search_entries_like(
        self,
        cid: str,
        query: str,
        *,
        kinds: tuple[str, ...] | None = None,
        limit: int = 10,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[EntryRow, float]]:
        """entries 短词回退：LIKE 子串扫（与 chunks 同口径，只在 cid 收窄后用）。"""
        sql = [
            "SELECT * FROM memory_entries WHERE cid = ? AND deleted_at IS NULL AND content LIKE ?"
        ]
        params: list[Any] = [cid, f"%{query}%"]
        if kinds:
            sql.append(f"AND kind IN ({_marks(len(kinds))})")
            params.extend(kinds)
        if since is not None:
            sql.append("AND occurred_from >= ?")
            params.append(dialect.to_iso(since))
        if until is not None:
            sql.append("AND occurred_from < ?")
            params.append(dialect.to_iso(until))
        sql.append("ORDER BY occurred_from DESC LIMIT ?")
        params.append(int(limit))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [(entry_from_row(dict(r)), float(dict(r)["content"].count(query))) for r in rows]

    def fetch_chunks(
        self,
        cid: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = None,
    ) -> list[ChunkRow]:
        sql = ["SELECT * FROM memory_chunks WHERE cid = ? AND deleted_at IS NULL"]
        params: list[Any] = [cid]
        if since is not None:
            sql.append("AND COALESCE(message_to, message_from) >= ?")
            params.append(dialect.to_iso(since))
        if until is not None:
            sql.append("AND message_from < ?")
            params.append(dialect.to_iso(until))
        sql.append("ORDER BY message_from DESC")
        if limit is not None:
            sql.append("LIMIT ?")
            params.append(int(limit))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [chunk_from_row(dict(row)) for row in rows]

    def search_chunks_by_vector(
        self,
        cid: str,
        vector: list[float],
        *,
        limit: int = 10,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[ChunkRow, float]]:
        """lite **没有向量检索**（契约 §13）。

        调用方（检索层）必须在拿到 `NotImplementedError` 后**自动退回关键词通路**，
        而不是让整个检索失败——lite 用户只是检索质量低一点，不是不能用。
        """
        raise NotImplementedError("lite 后端没有向量检索；请走关键词通路")

    def search_chunks_by_keyword(
        self,
        cid: str,
        query: str,
        *,
        limit: int = 10,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[ChunkRow, float]]:
        """关键词检索：FTS5 + trigram，**短词（<3 字）回退 LIKE**。

        为什么分两路：trigram 分词器最少要 3 个字符才能命中，1~2 字的中文词
        （「老张」「吃饭」）在 FTS5 里查不到。这类查询量小、候选集已被 `cid` 收窄，
        直接 LIKE 在这个量级是可接受的（契约 §13 明确允许）。
        """
        cleaned = query.strip()
        if not cleaned:
            return []
        if len(cleaned) < TRIGRAM_MIN_CHARS:
            return self._search_chunks_like(cid, cleaned, limit=limit, since=since, until=until)
        try:
            sql = [
                "SELECT c.*, bm25(memory_chunks_fts) AS score"
                " FROM memory_chunks_fts f"
                " JOIN memory_chunks c ON c.chunk_id = f.chunk_id"
                " WHERE memory_chunks_fts MATCH ? AND c.cid = ? AND c.deleted_at IS NULL"
            ]
            params: list[Any] = [f'"{cleaned}"', cid]
            if since is not None:
                sql.append("AND COALESCE(c.message_to, c.message_from) >= ?")
                params.append(dialect.to_iso(since))
            if until is not None:
                sql.append("AND c.message_from < ?")
                params.append(dialect.to_iso(until))
            sql.append("ORDER BY score LIMIT ?")
            params.append(int(limit))
            rows = self._conn.execute(" ".join(sql), params).fetchall()
        except sqlite3.OperationalError as exc:
            # FTS 表可能不存在（旧库 / 迁移失败）：退回 LIKE，不让检索整体挂掉
            logger.warning(f"FTS5 检索失败，退回 LIKE（{exc}）")
            return self._search_chunks_like(cid, cleaned, limit=limit, since=since, until=until)
        return [
            (
                chunk_from_row({k: v for k, v in dict(r).items() if k != "score"}),
                abs(float(r["score"])),
            )
            for r in rows
        ]

    def _search_chunks_like(
        self,
        cid: str,
        query: str,
        *,
        limit: int = 10,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[ChunkRow, float]]:
        """短词回退：`LIKE` 子串扫。**只在候选集已被 cid 收窄时用**。"""
        sql = [
            "SELECT * FROM memory_chunks WHERE cid = ? AND deleted_at IS NULL AND content LIKE ?"
        ]
        params: list[Any] = [cid, f"%{query}%"]
        if since is not None:
            sql.append("AND COALESCE(message_to, message_from) >= ?")
            params.append(dialect.to_iso(since))
        if until is not None:
            sql.append("AND message_from < ?")
            params.append(dialect.to_iso(until))
        sql.append("ORDER BY message_from DESC LIMIT ?")
        params.append(int(limit))
        rows = self._conn.execute(" ".join(sql), params).fetchall()
        # LIKE 没有分数概念：按出现次数给个粗略排序值，够上层融合用
        return [(chunk_from_row(dict(r)), float(dict(r)["content"].count(query))) for r in rows]

    # ------------------------------------------------------------ 会话与大会话

    def upsert_session(
        self,
        cid: str,
        session_id: str,
        *,
        source: str | None,
        started_at: datetime,
        last_active: datetime,
        message_count: int,
    ) -> None:
        self._conn.execute(
            "INSERT INTO memory_sessions (cid, session_id, source, started_at, last_active,"
            " message_count) VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(cid, session_id) DO UPDATE SET"
            " last_active = excluded.last_active, message_count = excluded.message_count",
            (
                cid,
                session_id,
                source,
                dialect.to_iso(started_at),
                dialect.to_iso(last_active),
                int(message_count),
            ),
        )

    def replace_conversations(
        self, cid: str, conversations: list[ConversationRow], *, computed_at: datetime
    ) -> int:
        """整体替换该 cid 的大会话分段（幂等：先删后插）。"""
        self._conn.execute("DELETE FROM memory_conversations WHERE cid = ?", (cid,))
        stamp = dialect.to_iso(computed_at)
        for conversation in conversations:
            self._conn.execute(
                "INSERT INTO memory_conversations (conversation_id, cid, started_at, ended_at,"
                " message_count, computed_at, covers_upto_id) VALUES (?,?,?,?,?,?,?)",
                (
                    conversation.conversation_id or str(uuid.uuid4()),
                    cid,
                    dialect.to_iso(conversation.started_at),
                    dialect.to_iso(conversation.ended_at),
                    conversation.message_count,
                    stamp,
                    conversation.covers_upto_id,
                ),
            )
        return len(conversations)

    def list_conversations(self, cid: str, *, limit: int = 50) -> list[ConversationRow]:
        rows = self._conn.execute(
            "SELECT * FROM memory_conversations WHERE cid = ? ORDER BY started_at DESC LIMIT ?",
            (cid, int(limit)),
        ).fetchall()
        return [conversation_from_row(dict(row)) for row in rows]

    # ------------------------------------------------------------ 身份解析

    def link_identity(
        self,
        cid: str,
        entity_id: str,
        *,
        platform: str,
        user_id: str,
        account_id: str | None = None,
        nickname: str | None = None,
        seen_at: datetime,
    ) -> None:
        """建立 / 更新平台身份映射。主键 `(cid, platform, user_id)`——**昵称不是标识**。

        昵称变更时记进 `nickname_history`（契约 §14：改名不该让人裂成两个实体）。
        """
        stamp = dialect.to_iso(seen_at)
        row = self._conn.execute(
            "SELECT entity_id, nickname, nickname_history FROM memory_identities"
            " WHERE cid = ? AND platform = ? AND user_id = ?",
            (cid, platform, user_id),
        ).fetchone()
        if row is None:
            history = [{"name": nickname, "at": stamp}] if nickname else []
            self._conn.execute(
                "INSERT INTO memory_identities (entity_id, cid, platform, user_id, account_id,"
                " nickname, nickname_history, first_seen, last_seen)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    entity_id,
                    cid,
                    platform,
                    user_id,
                    account_id,
                    nickname,
                    dialect.to_json(history),
                    stamp,
                    stamp,
                ),
            )
            return
        history = dialect.from_json(row["nickname_history"], [])
        old_nickname = row["nickname"]
        if nickname and nickname != old_nickname:
            history.append({"name": nickname, "at": stamp})
        self._conn.execute(
            "UPDATE memory_identities SET entity_id = ?, nickname = ?, nickname_history = ?,"
            " account_id = COALESCE(?, account_id), last_seen = ?"
            " WHERE cid = ? AND platform = ? AND user_id = ?",
            (
                entity_id,
                nickname or old_nickname,
                dialect.to_json(history),
                account_id,
                stamp,
                cid,
                platform,
                user_id,
            ),
        )

    def resolve_identity(self, cid: str, *, platform: str, user_id: str) -> str | None:
        """平台身份 → `entity_id`。**解析不到返回 `None`，不兜底**。"""
        row = self._conn.execute(
            "SELECT entity_id FROM memory_identities"
            " WHERE cid = ? AND platform = ? AND user_id = ?",
            (cid, platform, user_id),
        ).fetchone()
        return str(row[0]) if row else None


def _marks(count: int) -> str:
    """生成 `?,?,?` 这样的占位符串（sqlite 用问号）。"""
    return ",".join("?" * count)


def _normalize(name: str) -> str:
    """名字归一化：去首尾空白与标点、ASCII 小写（契约 §5.3 第一步）。"""
    text = name.strip().strip("'\"、，。！？.,!?")
    return text.lower()


__all__ = ["TRIGRAM_MIN_CHARS", "LiteBackend"]
