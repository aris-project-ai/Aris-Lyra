"""full 后端：PostgreSQL + pgvector。

## 与 lite 的一致与不同

**一致**：协议（`base.py`）、行类型、内容语义、衰减算法（共用 `memory.decay`）。
**不同**：

| 项 | full |
|---|---|
| 隔离 | 一个库一个 **schema**，所有表名走 `qualified()` |
| 向量 | `vector(N)` + HNSW，`search_chunks_by_vector` 真正可用 |
| 关键词 | `pg_trgm`（中文子串）+ tsvector（英文分词） |
| 时间 | `timestamptz`（只存 UTC），**偏移与 IANA 名必须另存** |
| 事务 | `conn.transaction()` 上下文，写方法不自己提交 |

## 为什么所有表名都带 schema

`AGENTS.md` §11：`search_path` 是连接级状态，池化连接会泄漏给下一个借到的人。
记忆库按角色分 schema，**必须显式限定**，否则 A 角色的查询能读到 B 角色的数据。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from psycopg.rows import dict_row

from .. import tokenize
from .base import (
    ChunkRow,
    ConversationRow,
    EntityRow,
    EntryRow,
    FactRow,
    MemoryBackend,
)
from .shared import (
    _vector_literal,
    chunk_from_row,
    conversation_from_row,
    entity_from_row,
    entry_from_row,
    fact_from_row,
)


class FullBackend(MemoryBackend):
    """PostgreSQL 后端。一个库 = 一个 schema，`cid` 仍在行上。

    **连接由调用方给**（`store.connect` 池化上下文），本类不持有连接池——
    池的生命周期归 `store`，记忆库只是借用人。
    """

    backend = "full"

    def __init__(self, conn: Any, schema: str) -> None:
        if not schema:
            raise ValueError("full 后端必须给 schema")
        self._conn = conn
        self.schema = schema

    def _t(self, table: str) -> str:
        """表引用（**必须**经这里拼 schema，绝不写裸表名）。"""
        from ...core.sql import qualified

        return qualified(table, self.schema)

    def close(self) -> None:
        """连接归 `store` 池管，本类不关（真正的关闭是 `store.pool_close`）。"""

    # ------------------------------------------------------------ 条目读写

    def insert_entries(self, entries: list[EntryRow]) -> list[str]:
        """批量插入条目。**不提交事务**——事务边界归调用方（抽取要整批成功或整批失败）。

        `entry_id` 由数据库 `gen_random_uuid()` 生成；调用方给的就用它。
        """
        ids: list[str] = []
        table = self._t("memory_entries")
        for entry in entries:
            row = self._conn.execute(
                f"INSERT INTO {table} (entry_id, cid, preset, kind, importance, mood,"
                " content, brief, occurred_from, occurred_from_tz, occurred_from_off,"
                " occurred_to, occurred_to_tz, occurred_to_off, weight, hit_count,"
                " last_reinforced_at, embedding, embedding_model, content_tsv, session_id,"
                " source_ref, schema_version, pinned_at, visibility, stale, meta)"
                " VALUES (COALESCE(%s::uuid, gen_random_uuid()), %s, %s, %s, %s, %s,"
                " %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s::tsvector, %s,"
                " %s::jsonb, %s, %s, %s, %s, %s::jsonb) RETURNING entry_id",
                (
                    entry.entry_id or None,
                    entry.cid,
                    entry.preset,
                    entry.kind,
                    entry.importance,
                    entry.mood,
                    entry.content,
                    entry.brief,
                    entry.occurred_from,
                    entry.occurred_from_tz,
                    entry.occurred_from_off,
                    entry.occurred_to,
                    entry.occurred_to_tz,
                    entry.occurred_to_off,
                    entry.weight,
                    entry.hit_count,
                    entry.last_reinforced_at or entry.occurred_from,
                    _vector_literal(entry.embedding) if entry.embedding else None,
                    entry.embedding_model,
                    # 中文分词在应用层做（PG 不知道中文怎么切词），与 chunks 口径一致
                    tokenize.to_tsvector_text(entry.content) or None,
                    entry.session_id,
                    _jsonb(entry.source_ref),
                    entry.schema_version,
                    entry.pinned_at,
                    entry.visibility,
                    entry.stale,
                    _jsonb(entry.meta),
                ),
            ).fetchone()
            ids.append(str(row[0]))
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
        sql = [f"SELECT * FROM {self._t('memory_entries')} WHERE cid = %s"]
        params: list[Any] = [cid]
        if kinds:
            sql.append("AND kind = ANY(%s)")
            params.append(list(kinds))
        if presets:
            sql.append("AND preset = ANY(%s)")
            params.append(list(presets))
        if visibility:
            sql.append("AND visibility = ANY(%s)")
            params.append(list(visibility))
        if since is not None:
            sql.append("AND occurred_from >= %s")
            params.append(since)
        if until is not None:
            sql.append("AND occurred_from < %s")
            params.append(until)
        if not include_deleted:
            sql.append("AND deleted_at IS NULL")
        sql.append("ORDER BY occurred_from DESC")
        if limit is not None:
            sql.append("LIMIT %s")
            params.append(int(limit))
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(" ".join(sql), params)
            rows = cur.fetchall()
        return [entry_from_row(dict(row)) for row in rows]

    def get_entry(self, cid: str, entry_id: str) -> EntryRow | None:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"SELECT * FROM {self._t('memory_entries')} WHERE cid = %s AND entry_id = %s",
                (cid, entry_id),
            )
            row = cur.fetchone()
        return entry_from_row(row) if row else None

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
            sets.append(f"{key} = %s::jsonb" if key == "meta" else f"{key} = %s")
            params.append(_jsonb(value) if key == "meta" else value)
        params.extend([cid, entry_id])
        cur = self._conn.execute(
            f"UPDATE {self._t('memory_entries')} SET {', '.join(sets)}"
            " WHERE cid = %s AND entry_id = %s",
            params,
        )
        return (cur.rowcount or 0) > 0

    def soft_delete_entry(self, cid: str, entry_id: str, when: datetime) -> bool:
        cur = self._conn.execute(
            f"UPDATE {self._t('memory_entries')} SET deleted_at = %s"
            " WHERE cid = %s AND entry_id = %s",
            (when, cid, entry_id),
        )
        return (cur.rowcount or 0) > 0

    def hard_delete_entry(self, cid: str, entry_id: str) -> bool:
        cur = self._conn.execute(
            f"DELETE FROM {self._t('memory_entries')} WHERE cid = %s AND entry_id = %s",
            (cid, entry_id),
        )
        return (cur.rowcount or 0) > 0

    def purge_extraction(self, cid: str, extract_key: str) -> int:
        """删上一次抽取的产物（重试幂等）；返回删掉的事件条数。

        只删 `updated_by='extraction'` 的事实：模型经 `memory_update_fact`、
        用户经 WebUI / CLI 改过的事实不能因为重跑而丢。
        """
        entries = self._t("memory_entries")
        with self._conn.cursor() as cur:
            cur.execute(
                f"SELECT entry_id FROM {entries}"
                " WHERE cid = %s AND source_ref->>'extract_key' = %s",
                (cid, extract_key),
            )
            ids = [row[0] for row in cur.fetchall()]
        if not ids:
            return 0
        # 传字符串数组:psycopg 对 list[UUID] 的适配不可靠(会当单个 uuid 文本发出)
        text_ids = [str(entry_id) for entry_id in ids]
        self._conn.execute(
            f"DELETE FROM {self._t('memory_facts')}"
            " WHERE cid = %s AND source_event_id = ANY(%s::uuid[])"
            " AND updated_by = 'extraction'",
            (cid, text_ids),
        )
        self._conn.execute(
            f"DELETE FROM {self._t('memory_event_entities')} WHERE event_id = ANY(%s::uuid[])",
            (text_ids,),
        )
        self._conn.execute(
            f"DELETE FROM {entries} WHERE cid = %s AND entry_id = ANY(%s::uuid[])",
            (cid, text_ids),
        )
        return len(ids)

    def link_event_entities(self, event_id: str, links: list[tuple[str, str]]) -> None:
        """写事件↔实体关联（重复的忽略）。"""
        table = self._t("memory_event_entities")
        for entity_id, role in links:
            self._conn.execute(
                f"INSERT INTO {table} (event_id, entity_id, role) VALUES (%s, %s, %s)"
                " ON CONFLICT DO NOTHING",
                (event_id, entity_id, role),
            )

    # ------------------------------------------------------------ 命中与晋升

    def record_hits(self, cid: str, entry_ids: list[str], hit_at: datetime) -> int:
        """记录真实命中：写 `memory_hits` + 累加 `hit_count` + 重置续命时钟。

        **`weight` 一个字都不改**——契约 §4.3：命中只续命，不改基准权重。
        """
        if not entry_ids:
            return 0
        # 自然日按**本地时区**切（契约：活跃天按进程本地时区切日）
        day = hit_at.astimezone().date()
        written = 0
        for entry_id in entry_ids:
            cur = self._conn.execute(
                f"INSERT INTO {self._t('memory_hits')} (entry_id, cid, hit_on, hit_at)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (entry_id, hit_at) DO NOTHING",
                (entry_id, cid, day, hit_at),
            )
            if (cur.rowcount or 0) > 0:
                written += 1
            self._conn.execute(
                f"UPDATE {self._t('memory_entries')}"
                " SET hit_count = hit_count + 1, last_reinforced_at = %s"
                " WHERE cid = %s AND entry_id = %s",
                (hit_at, cid, entry_id),
            )
        return written

    def distinct_hit_days(
        self, cid: str, entry_id: str, *, since: datetime, until: datetime
    ) -> int:
        """窗口内被命中的**不同自然日**数（晋升判定的输入）。"""
        row = self._conn.execute(
            f"SELECT COUNT(DISTINCT hit_on) FROM {self._t('memory_hits')}"
            " WHERE cid = %s AND entry_id = %s AND hit_at >= %s AND hit_at < %s",
            (cid, entry_id, since, until),
        ).fetchone()
        return int(row[0]) if row else 0

    def promote_entry(self, cid: str, entry_id: str, *, preset: str, weight: int) -> bool:
        """晋升：改 `preset` 与基准 `weight`，**不动 `last_reinforced_at`**。"""
        cur = self._conn.execute(
            f"UPDATE {self._t('memory_entries')} SET preset = %s, weight = %s"
            " WHERE cid = %s AND entry_id = %s",
            (preset, weight, cid, entry_id),
        )
        return (cur.rowcount or 0) > 0

    # ------------------------------------------------------------ 实体与事实

    def upsert_entity(self, entity: EntityRow) -> str:
        """按 `entity_id` upsert 一个实体，返回 id。"""
        row = self._conn.execute(
            f"INSERT INTO {self._t('memory_entities')}"
            " (entity_id, cid, type, name, aliases, is_owner, impression, importance,"
            " importance_source, pinned_at, first_seen, last_seen)"
            " VALUES (COALESCE(%s::uuid, gen_random_uuid()), %s, %s, %s, %s::jsonb, %s,"
            " %s, %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now()))"
            " ON CONFLICT (entity_id) DO UPDATE SET"
            " name = EXCLUDED.name, aliases = EXCLUDED.aliases,"
            " is_owner = EXCLUDED.is_owner, impression = EXCLUDED.impression,"
            " importance = EXCLUDED.importance,"
            " importance_source = EXCLUDED.importance_source,"
            " pinned_at = EXCLUDED.pinned_at, last_seen = EXCLUDED.last_seen"
            " RETURNING entity_id",
            (
                entity.entity_id or None,
                entity.cid,
                entity.type,
                entity.name,
                _jsonb(entity.aliases),
                entity.is_owner,
                entity.impression,
                entity.importance,
                entity.importance_source,
                entity.pinned_at,
                entity.first_seen,
                entity.last_seen,
            ),
        ).fetchone()
        return str(row[0])

    def get_entity(self, cid: str, entity_id: str) -> EntityRow | None:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"SELECT * FROM {self._t('memory_entities')} WHERE cid = %s AND entity_id = %s",
                (cid, entity_id),
            )
            row = cur.fetchone()
        return entity_from_row(row) if row else None

    def find_entities_by_name(
        self, cid: str, name: str, *, types: tuple[str, ...] | None = None, limit: int = 5
    ) -> list[EntityRow]:
        """按名字 / 别名匹配（大小写不敏感）。

        **不做向量消歧**——那是 `facts/entities.py` 的事（它才需要 embedding 与地板偏移）。
        这里只回答「有没有叫这个名字的」，保持后端职责单一。
        """
        sql = [
            f"SELECT * FROM {self._t('memory_entities')}"
            " WHERE cid = %s AND (lower(name) = lower(%s) OR aliases @> %s::jsonb)"
        ]
        params: list[Any] = [cid, name, _jsonb([name])]
        if types:
            sql.append("AND type = ANY(%s)")
            params.append(list(types))
        sql.append("ORDER BY importance DESC LIMIT %s")
        params.append(int(limit))
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(" ".join(sql), params)
            rows = cur.fetchall()
        return [entity_from_row(dict(row)) for row in rows]

    def list_entities(
        self,
        cid: str,
        *,
        with_card_only: bool = False,
        min_importance: int | None = None,
        limit: int | None = None,
    ) -> list[EntityRow]:
        """列实体。`with_card_only=True` 只返回**有卡**的实体（现算，不存字段）。"""
        sql = [f"SELECT e.* FROM {self._t('memory_entities')} e WHERE e.cid = %s"]
        params: list[Any] = [cid]
        if with_card_only:
            sql.append(
                "AND (EXISTS (SELECT 1 FROM " + self._t("memory_facts") + " f"
                " WHERE f.cid = e.cid AND f.subject_id = e.entity_id"
                " AND f.status = 'active')"
                " OR EXISTS (SELECT 1 FROM " + self._t("memory_identities") + " i"
                " WHERE i.cid = e.cid AND i.entity_id = e.entity_id))"
            )
        if min_importance is not None:
            sql.append("AND e.importance >= %s")
            params.append(int(min_importance))
        sql.append("ORDER BY e.importance DESC, e.last_seen DESC")
        if limit is not None:
            sql.append("LIMIT %s")
            params.append(int(limit))
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(" ".join(sql), params)
            rows = cur.fetchall()
        return [entity_from_row(dict(row)) for row in rows]

    def insert_fact(self, fact: FactRow) -> str:
        """插入一条事实。**`valid_to` 只写抽取给的值**，绝不拿 `now()` 冒充现实失效。"""
        row = self._conn.execute(
            f"INSERT INTO {self._t('memory_facts')}"
            " (fact_id, cid, subject_id, predicate, object_entity_id, object_literal,"
            " confidence, source_kind, evidence, source_event_id, updated_by, valence,"
            " status, weight, confirm_count, last_reinforced_at, valid_from, valid_to,"
            " superseded_at)"
            " VALUES (COALESCE(%s::uuid, gen_random_uuid()), %s, %s, %s, %s, %s,"
            " %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, %s), %s, %s, %s)"
            " RETURNING fact_id",
            (
                fact.fact_id or None,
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
                fact.last_reinforced_at,
                fact.valid_from,
                fact.valid_from,
                fact.valid_to,
                fact.superseded_at,
            ),
        ).fetchone()
        return str(row[0])

    def active_facts(
        self,
        cid: str,
        *,
        subject_id: str | None = None,
        predicates: tuple[str, ...] | None = None,
        limit: int | None = None,
    ) -> list[FactRow]:
        """取生效中的事实：`status=active` 且未过现实失效时间。"""
        sql = [
            f"SELECT * FROM {self._t('memory_facts')} WHERE cid = %s AND status = 'active'"
            " AND (valid_to IS NULL OR valid_to > now())"
        ]
        params: list[Any] = [cid]
        if subject_id is not None:
            sql.append("AND subject_id = %s")
            params.append(subject_id)
        if predicates:
            sql.append("AND predicate = ANY(%s)")
            params.append(list(predicates))
        sql.append("ORDER BY last_reinforced_at DESC")
        if limit is not None:
            sql.append("LIMIT %s")
            params.append(int(limit))
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(" ".join(sql), params)
            rows = cur.fetchall()
        return [fact_from_row(dict(row)) for row in rows]

    def supersede_fact(self, cid: str, fact_id: str, *, when: datetime) -> int:
        """把事实标 `superseded` + `superseded_at`。**不填 `valid_to`**（世界时间不猜）。"""
        cur = self._conn.execute(
            f"UPDATE {self._t('memory_facts')} SET status = 'superseded', superseded_at = %s"
            " WHERE cid = %s AND fact_id = %s",
            (when, cid, fact_id),
        )
        return cur.rowcount or 0

    def get_fact(self, cid: str, fact_id: str) -> FactRow | None:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"SELECT * FROM {self._t('memory_facts')} WHERE cid = %s AND fact_id = %s",
                (cid, fact_id),
            )
            row = cur.fetchone()
        return fact_from_row(dict(row)) if row else None

    def confirm_fact(self, cid: str, fact_id: str, *, when: datetime) -> bool:
        cur = self._conn.execute(
            f"UPDATE {self._t('memory_facts')}"
            " SET confirm_count = confirm_count + 1, last_reinforced_at = %s"
            " WHERE cid = %s AND fact_id = %s",
            (when, cid, fact_id),
        )
        return (cur.rowcount or 0) > 0

    def reassign_facts(self, cid: str, from_entity: str, to_entity: str) -> int:
        facts = self._t("memory_facts")
        first = self._conn.execute(
            f"UPDATE {facts} SET subject_id = %s WHERE cid = %s AND subject_id = %s",
            (to_entity, cid, from_entity),
        )
        second = self._conn.execute(
            f"UPDATE {facts} SET object_entity_id = %s WHERE cid = %s AND object_entity_id = %s",
            (to_entity, cid, from_entity),
        )
        return (first.rowcount or 0) + (second.rowcount or 0)

    def reassign_identities(self, cid: str, from_entity: str, to_entity: str) -> int:
        cur = self._conn.execute(
            f"UPDATE {self._t('memory_identities')} SET entity_id = %s"
            " WHERE cid = %s AND entity_id = %s",
            (to_entity, cid, from_entity),
        )
        return cur.rowcount or 0

    def reassign_event_entities(self, from_entity: str, to_entity: str) -> int:
        links = self._t("memory_event_entities")
        inserted = self._conn.execute(
            f"INSERT INTO {links} (event_id, entity_id, role)"
            f" SELECT event_id, %s, role FROM {links} WHERE entity_id = %s"
            " ON CONFLICT DO NOTHING",
            (to_entity, from_entity),
        )
        self._conn.execute(f"DELETE FROM {links} WHERE entity_id = %s", (from_entity,))
        return inserted.rowcount or 0

    def delete_entity(self, cid: str, entity_id: str) -> bool:
        cur = self._conn.execute(
            f"DELETE FROM {self._t('memory_entities')} WHERE cid = %s AND entity_id = %s",
            (cid, entity_id),
        )
        return (cur.rowcount or 0) > 0

    def list_identities(self, cid: str, entity_id: str | None = None) -> list[dict[str, Any]]:
        sql = (
            "SELECT platform, account_id, user_id, nickname, nickname_history,"
            " first_seen, last_seen"
            f" FROM {self._t('memory_identities')} WHERE cid = %s"
        )
        params: list[Any] = [cid]
        if entity_id is not None:
            sql += " AND entity_id = %s"
            params.append(entity_id)
        sql += " ORDER BY last_seen DESC"
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]

    # ------------------------------------------------------------ 语义块

    def insert_chunks(self, chunks: list[ChunkRow]) -> list[str]:
        """批量插入语义块。块**自带正文**，`source_ref` 只做溯源（不反查 chat）。"""
        ids: list[str] = []
        for chunk in chunks:
            row = self._conn.execute(
                f"INSERT INTO {self._t('memory_chunks')}"
                " (chunk_id, cid, session_id, content, content_tsv, source_ref,"
                " message_from, message_to, message_count, embedding_model, embedding)"
                " VALUES (COALESCE(%s::uuid, gen_random_uuid()), %s, %s, %s,"
                " %s::tsvector, %s::jsonb, %s, %s, %s, %s, %s::vector)"
                " ON CONFLICT (chunk_id) DO NOTHING RETURNING chunk_id",
                (
                    chunk.chunk_id or None,
                    chunk.cid,
                    chunk.session_id,
                    chunk.content,
                    # 中文分词在应用层做（PG 不知道中文怎么切词）
                    tokenize.to_tsvector_text(chunk.content) or None,
                    _jsonb(chunk.source_ref),
                    chunk.message_from,
                    chunk.message_to,
                    chunk.message_count,
                    chunk.embedding_model,
                    _vector_literal(chunk.embedding) if chunk.embedding else None,
                ),
            ).fetchone()
            # 冲突(重试)时不返回行;id 已存在,照样记进结果
            ids.append(str(row[0]) if row is not None else str(chunk.chunk_id))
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
        """事件向量近邻检索，返回 `(条目, 距离)` 升序（cosine 距离）。"""
        from ...core import call

        where = "cid = %s AND deleted_at IS NULL AND embedding IS NOT NULL"
        params: list[Any] = [cid]
        if kinds:
            where += " AND kind = ANY(%s)"
            params.append(list(kinds))
        if since is not None:
            where += " AND occurred_from >= %s"
            params.append(since)
        if until is not None:
            where += " AND occurred_from < %s"
            params.append(until)
        rows = call(
            "store.vector.search",
            "memory_entries",
            vector,
            limit=limit,
            schema=self.schema,
            where=where,
            params=tuple(params),
        )
        return [(entry_from_row(dict(row)), float(row["distance"])) for row in rows or []]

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
        """条目关键词检索：jieba 分词 + tsvector（总结 / 两周记走这条）。"""
        tsquery = tokenize.to_tsquery_text(query)
        if not tsquery:
            return []
        sql = [
            f"SELECT *, ts_rank(content_tsv, q) AS score"
            f" FROM {self._t('memory_entries')}, to_tsquery('simple', %s) AS q"
            " WHERE cid = %s AND deleted_at IS NULL AND content_tsv @@ q"
        ]
        params: list[Any] = [tsquery, cid]
        if kinds:
            sql.append("AND kind = ANY(%s)")
            params.append(list(kinds))
        if since is not None:
            sql.append("AND occurred_from >= %s")
            params.append(since)
        if until is not None:
            sql.append("AND occurred_from < %s")
            params.append(until)
        sql.append("ORDER BY score DESC LIMIT %s")
        params.append(int(limit))
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(" ".join(sql), params)
            rows = cur.fetchall()
        return [
            (
                entry_from_row({k: v for k, v in dict(row).items() if k != "score"}),
                float(row["score"]),
            )
            for row in rows
        ]

    def fetch_chunks(
        self,
        cid: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = None,
    ) -> list[ChunkRow]:
        sql = [f"SELECT * FROM {self._t('memory_chunks')} WHERE cid = %s AND deleted_at IS NULL"]
        params: list[Any] = [cid]
        if since is not None:
            sql.append("AND COALESCE(message_to, message_from) >= %s")
            params.append(since)
        if until is not None:
            sql.append("AND message_from < %s")
            params.append(until)
        sql.append("ORDER BY message_from DESC")
        if limit is not None:
            sql.append("LIMIT %s")
            params.append(int(limit))
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(" ".join(sql), params)
            rows = cur.fetchall()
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
        """向量近邻检索（HNSW），返回 `(块, 距离)` 升序。

        走 `store.vector.search`（通用 helper，不含业务语义），表名带 schema。
        时间按消息范围重叠过滤（块是一段对话，跨边界也算命中时段）。
        """
        from ...core import call

        where = "cid = %s AND deleted_at IS NULL AND embedding IS NOT NULL"
        params: list[Any] = [cid]
        if since is not None:
            where += " AND COALESCE(message_to, message_from) >= %s"
            params.append(since)
        if until is not None:
            where += " AND message_from < %s"
            params.append(until)
        rows = call(
            "store.vector.search",
            "memory_chunks",
            vector,
            limit=limit,
            schema=self.schema,
            where=where,
            params=tuple(params),
        )
        return [(chunk_from_row(dict(row)), float(row["distance"])) for row in rows or []]

    def search_chunks_by_keyword(
        self,
        cid: str,
        query: str,
        *,
        limit: int = 10,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[ChunkRow, float]]:
        """关键词检索：**应用层 jieba 分词 + tsvector**（中文）。

        为什么不是 `pg_trgm`：实测它对中文完全无效（`show_trgm` 返回空数组）。
        为什么不是 PG 分词扩展：需要用户装 PG 扩展，违反「运行时不改代码」。

        走 `content_tsv @@ to_tsquery` + GIN 索引（迁移 008 建好）。
        用 `simple` 配置：分词已经在应用层做完，PG 不该再做一次。
        """
        # 应用层 jieba 分词 → tsquery（词之间 AND）；全停用词则没有关键词通路
        tsquery = tokenize.to_tsquery_text(query)
        if not tsquery:
            return []
        sql = [
            f"SELECT *, ts_rank(content_tsv, q) AS score"
            f" FROM {self._t('memory_chunks')}, to_tsquery('simple', %s) AS q"
            " WHERE cid = %s AND deleted_at IS NULL"
            " AND content_tsv @@ q"
        ]
        params: list[Any] = [tsquery, cid]
        if since is not None:
            sql.append("AND COALESCE(message_to, message_from) >= %s")
            params.append(since)
        if until is not None:
            sql.append("AND message_from < %s")
            params.append(until)
        sql.append("ORDER BY score DESC LIMIT %s")
        params.append(int(limit))
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(" ".join(sql), params)
            rows = cur.fetchall()
        return [
            (
                chunk_from_row({k: v for k, v in dict(row).items() if k != "score"}),
                float(row["score"]),
            )
            for row in rows
        ]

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
            f"INSERT INTO {self._t('memory_sessions')}"
            " (cid, session_id, source, started_at, last_active, message_count)"
            " VALUES (%s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (cid, session_id) DO UPDATE SET"
            " last_active = EXCLUDED.last_active, message_count = EXCLUDED.message_count",
            (cid, session_id, source, started_at, last_active, message_count),
        )

    def replace_conversations(
        self, cid: str, conversations: list[ConversationRow], *, computed_at: datetime
    ) -> int:
        """整体替换该 cid 的大会话分段（幂等：先删后插，同一事务内）。

        大会话按需重算，**不引定时器**（契约 §4.7）。同步重算是可接受的：
        实测 6 万条消息聚类的耗时在 109 ms 量级（`S10` §7.2）。
        """
        self._conn.execute(f"DELETE FROM {self._t('memory_conversations')} WHERE cid = %s", (cid,))
        for conversation in conversations:
            self._conn.execute(
                f"INSERT INTO {self._t('memory_conversations')}"
                " (conversation_id, cid, started_at, ended_at, message_count, computed_at,"
                " covers_upto_id)"
                " VALUES (COALESCE(%s::uuid, gen_random_uuid()), %s, %s, %s, %s, %s, %s)",
                (
                    conversation.conversation_id or None,
                    cid,
                    conversation.started_at,
                    conversation.ended_at,
                    conversation.message_count,
                    computed_at,
                    conversation.covers_upto_id,
                ),
            )
        return len(conversations)

    def list_conversations(self, cid: str, *, limit: int = 50) -> list[ConversationRow]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"SELECT * FROM {self._t('memory_conversations')} WHERE cid = %s"
                " ORDER BY started_at DESC LIMIT %s",
                (cid, int(limit)),
            )
            rows = cur.fetchall()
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

        昵称变更记进 `nickname_history`（契约 §14：改名不该让人裂成两个实体）。
        """
        table = self._t("memory_identities")
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"SELECT nickname, nickname_history FROM {table}"
                " WHERE cid = %s AND platform = %s AND user_id = %s",
                (cid, platform, user_id),
            )
            existing = cur.fetchone()
        if existing is None:
            history = [{"name": nickname, "at": seen_at.isoformat()}] if nickname else []
            self._conn.execute(
                f"INSERT INTO {table}"
                " (entity_id, cid, platform, user_id, account_id, nickname,"
                " nickname_history, first_seen, last_seen)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)"
                " ON CONFLICT (cid, platform, user_id) DO UPDATE SET"
                " entity_id = EXCLUDED.entity_id, nickname = EXCLUDED.nickname,"
                " nickname_history = EXCLUDED.nickname_history,"
                " account_id = COALESCE(EXCLUDED.account_id, " + table + ".account_id),"
                " last_seen = EXCLUDED.last_seen",
                (
                    entity_id,
                    cid,
                    platform,
                    user_id,
                    account_id,
                    nickname,
                    _jsonb(history),
                    seen_at,
                    seen_at,
                ),
            )
            return
        history = list(existing.get("nickname_history") or [])
        old_nickname = existing.get("nickname")
        if nickname and nickname != old_nickname:
            history.append({"name": nickname, "at": seen_at.isoformat()})
        self._conn.execute(
            f"UPDATE {table} SET entity_id = %s, nickname = %s, nickname_history = %s::jsonb,"
            " account_id = COALESCE(%s, account_id), last_seen = %s"
            " WHERE cid = %s AND platform = %s AND user_id = %s",
            (
                entity_id,
                nickname or old_nickname,
                _jsonb(history),
                account_id,
                seen_at,
                cid,
                platform,
                user_id,
            ),
        )

    def resolve_identity(self, cid: str, *, platform: str, user_id: str) -> str | None:
        """平台身份 → `entity_id`。**解析不到返回 `None`，不兜底**。

        契约原文的「按 `last_seen` 兜底」**不实现**——那会把 A 的话记到 B 头上。
        正确做法由上层（`service.resolve_speaker`）新建实体。
        """
        row = self._conn.execute(
            f"SELECT entity_id FROM {self._t('memory_identities')}"
            " WHERE cid = %s AND platform = %s AND user_id = %s",
            (cid, platform, user_id),
        ).fetchone()
        return str(row[0]) if row else None


def _jsonb(value: Any) -> str:
    """Python 值 → JSON 字符串（交给 `%s::jsonb` 转换）。"""
    import json

    return json.dumps(value, ensure_ascii=False, default=str)


__all__ = ["FullBackend"]
