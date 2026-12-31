"""记忆库的结构迁移定义（两套方言，同一套语义）。

**逐库执行**，不用全局 `store_schema_migrations`（`MEMORY.md` §10）：
全局表按 `(owner, version)` 唯一，表达不了「A 库升到 v3、B 库还停在 v1」——
每个记忆库是独立实例，各有自己的结构版本，所以记在库内的 `memory_migrations`。

本文件只放 **DDL 定义**；执行器在 `library/upgrade.py`（对某一个库执行）。

## 为什么所有表名都走 `qualified()`

记忆库是「一个 PG schema 一个库」。DDL 若写裸表名，会落到连接的 `search_path`
（通常是 `public`）——**所有记忆库会挤进同一个 schema 并撞名**，而且 `memory_migrations`
会退化成全局一份，「逐库版本」直接失效（2026-12-08 实测踩到）。

因此：**每条 DDL 都显式带 schema，不用 `SET search_path`**。理由见
`docs/process/v1/S10-memory-character.md` §7.1：连接池不重置 `search_path`，
池化连接会把设置泄漏给下一个借到的人。

## 方言差异（每条都要问「两边都成立吗」）

| 项 | full（PG） | lite（SQLite） |
|---|---|---|
| 时间 | `timestamptz`（UTC） | ISO8601 TEXT（自带偏移） |
| JSON | `jsonb` | TEXT |
| 主键 uuid | `gen_random_uuid()` 默认值 | 应用层生成 |
| 向量 | `vector(N)`，N 由库绑定模型决定 | 无此列 |
| 部分唯一索引 | 支持 | **支持**（SQLite 有 partial index） |

**迁移不可改写**：一旦发布只追加新版本；`(version, name)` 在同一个库里必须一致，
改名即报错（与 `store/migrate.py` 的 `_check_drift` 同语义）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# 每个记忆库都必须有的核心表（探测「是否已初始化」时按它判断）
CORE_TABLES: tuple[str, ...] = (
    "memory_library",
    "memory_migrations",
    "memory_entries",
)

BACKEND_FULL = "full"
BACKEND_LITE = "lite"


@dataclass(frozen=True)
class MigrationContext:
    """执行迁移时需要的库上下文。

    `schema` 是**安全边界与正确性前提**：full 库的每条 DDL 都要用它限定表名，
    否则表会建到 `public`、所有库互相撞名。lite 库为 None（一个文件就是一个库）。

    `embedding_dim` 决定 `vector(N)` 的宽度——**由库绑定的模型决定，不是项目常量**。
    换模型走影子表全量重建，不在原地改维度。
    """

    backend: str
    embedding_dim: int
    schema: str | None = None

    def __post_init__(self) -> None:
        """校验：full 必须给 schema，lite 必须不给。"""
        if self.backend == BACKEND_FULL and not self.schema:
            raise ValueError("full 后端的 MigrationContext 必须给 schema（否则表会建到 public）")
        if self.backend == BACKEND_LITE and self.schema:
            raise ValueError("lite 后端不该有 schema（一个文件就是一个库）")
        if self.backend == BACKEND_FULL and self.embedding_dim <= 0:
            raise ValueError(f"embedding_dim 必须为正，得到 {self.embedding_dim}")


@dataclass(frozen=True)
class MemoryMigration:
    """一条记忆库迁移：`version` 在库内递增，`up` 只做 DDL。"""

    version: int
    name: str
    up: Callable[[Any, MigrationContext], None]

    @property
    def id(self) -> str:
        return f"memory:{self.version:03d}"


def _table(ctx: MigrationContext, name: str) -> str:
    """表引用：full 带 schema，lite 用裸名。

    所有 DDL 必须经过这个函数——直接写裸表名就是那个「全挤进 public」的 bug。
    """
    if ctx.schema:
        from ..core.sql import qualified

        return qualified(name, ctx.schema)
    return name


def _is_full(ctx: MigrationContext) -> bool:
    return ctx.backend == BACKEND_FULL


# ---------------------------------------------------------------- 001 库自描述


def _v001_library(conn: Any, ctx: MigrationContext) -> None:
    """库自描述 + 结构版本。

    `memory_library` 是「库自己说自己是什么」的唯一位置——**不设全局注册表**，
    避免「注册表与实际库不一致」的第二个真相源（MEMORY.md §1.1）。
    """
    library = _table(ctx, "memory_library")
    migrations = _table(ctx, "memory_migrations")
    if _is_full(ctx):
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {library} (
                library_id         uuid        PRIMARY KEY,
                name               text        NOT NULL,
                backend            text        NOT NULL,
                embedding_provider text,
                embedding_model    text,
                embedding_revision text,
                embedding_dim      integer,
                created_at         timestamptz NOT NULL DEFAULT now(),
                updated_at         timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {migrations} (
                version    integer     PRIMARY KEY,
                name       text        NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        return
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {library} (
            library_id         TEXT    PRIMARY KEY,
            name               TEXT    NOT NULL,
            backend            TEXT    NOT NULL,
            embedding_provider TEXT,
            embedding_model    TEXT,
            embedding_revision TEXT,
            embedding_dim      INTEGER,
            created_at         TEXT    NOT NULL,
            updated_at         TEXT    NOT NULL
        )
        """
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {migrations} (
            version    INTEGER PRIMARY KEY,
            name       TEXT    NOT NULL,
            applied_at TEXT    NOT NULL
        )
        """
    )


# ---------------------------------------------------------------- 002 记忆条目


def _v002_entries(conn: Any, ctx: MigrationContext) -> None:
    """记忆条目（事件 / compact / 两周记三层产物）。

    时区三列（2026-12-08 定）：`timestamptz` 在 PG 里**只存 UTC、不存时区**，
    所以「这条记忆发生在对方的哪个时区」必须另存，否则回算历史本地时间会错
    （夏令时、跨时区都会翻车）。

    - `occurred_tz`：IANA 时区名（如 `Asia/Shanghai`），**不是偏移数字**——
      偏移随夏令时变，只存偏移就永远不知道那是哪座城市；
    - `occurred_off`：当时的实际偏移（秒），记录历史真相（同一时区名在不同日期偏移不同）。

    lite 没有 `timestamptz`，时间存 ISO8601 TEXT（自带偏移），只额外存 `_tz`。
    """
    table = _table(ctx, "memory_entries")
    if _is_full(ctx):
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {table} (
                entry_id           uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
                cid                text        NOT NULL,
                preset             text        NOT NULL,
                kind               text        NOT NULL,
                importance         real,
                mood               text,
                content            text        NOT NULL,
                brief              text,
                occurred_from      timestamptz NOT NULL,
                occurred_from_tz   text,
                occurred_from_off  integer,
                occurred_to        timestamptz,
                occurred_to_tz     text,
                occurred_to_off    integer,
                weight             integer     NOT NULL DEFAULT 128,
                hit_count          integer     NOT NULL DEFAULT 0,
                last_reinforced_at timestamptz NOT NULL DEFAULT now(),
                embedding          vector({ctx.embedding_dim}),
                embedding_model    text,
                session_id         text,
                source_ref         jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
                schema_version     text        NOT NULL,
                pinned_at          timestamptz,
                visibility         text        NOT NULL DEFAULT 'normal',
                stale              boolean     NOT NULL DEFAULT false,
                meta               jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
                created_at         timestamptz NOT NULL DEFAULT now(),
                deleted_at         timestamptz,
                CHECK (kind IN ('event', 'compact', 'digest', 'fortnightly_journal'))
            )
            """
        )
    else:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {table} (
                entry_id           TEXT    PRIMARY KEY,
                cid                TEXT    NOT NULL,
                preset             TEXT    NOT NULL,
                kind               TEXT    NOT NULL,
                importance         REAL,
                mood               TEXT,
                content            TEXT    NOT NULL,
                brief              TEXT,
                occurred_from      TEXT    NOT NULL,
                occurred_from_tz   TEXT,
                occurred_to        TEXT,
                occurred_to_tz     TEXT,
                weight             INTEGER NOT NULL DEFAULT 128,
                hit_count          INTEGER NOT NULL DEFAULT 0,
                last_reinforced_at TEXT    NOT NULL,
                embedding_model    TEXT,
                session_id         TEXT,
                source_ref         TEXT    NOT NULL DEFAULT '{{}}',
                schema_version     TEXT    NOT NULL,
                pinned_at          TEXT,
                visibility         TEXT    NOT NULL DEFAULT 'normal',
                stale              INTEGER NOT NULL DEFAULT 0,
                meta               TEXT    NOT NULL DEFAULT '{{}}',
                created_at         TEXT    NOT NULL,
                deleted_at         TEXT
            )
            """
        )
    # 「活跃」部分索引：注入与列表页都按 cid + 时间倒序取，且只看未删除的
    if _is_full(ctx):
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_entries_cid_recent "
            f"ON {table} (cid, preset, kind, occurred_from DESC)"
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_entries_active "
            f"ON {table} (cid, occurred_from DESC) WHERE deleted_at IS NULL"
        )
    else:
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_entries_cid_recent "
            f"ON {table} (cid, preset, kind, occurred_from DESC)"
        )


# ---------------------------------------------------------------- 003 实体


def _v003_entities(conn: Any, ctx: MigrationContext) -> None:
    """实体（身份）与平台身份映射。

    **实体 ≠ 人物卡**：这里只表示「我认得这个身份」。有没有卡由查询现算
    （有事实 或 有直接对话才算），**不存字段**——存了就会漂移（MEMORY.md §5.4）。

    `attrs` 已移除（2026-12-09 查证：全仓零使用、无定义，是空字段）。
    用户想写的结构化备注走 `impression`（自由文本）或专表，不复用死字段。
    """
    entities = _table(ctx, "memory_entities")
    identities = _table(ctx, "memory_identities")
    if _is_full(ctx):
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {entities} (
                entity_id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
                cid               text        NOT NULL,
                type              text        NOT NULL,
                name              text        NOT NULL,
                aliases           jsonb       NOT NULL DEFAULT '[]'::jsonb,
                is_owner          boolean     NOT NULL DEFAULT false,
                impression        text,
                importance        integer     NOT NULL DEFAULT 50,
                importance_source text        NOT NULL DEFAULT 'default',
                pinned_at         timestamptz,
                first_seen        timestamptz NOT NULL DEFAULT now(),
                last_seen         timestamptz NOT NULL DEFAULT now(),
                CHECK (type IN ('person', 'place', 'thing', 'org', 'world'))
            )
            """
        )
        # 主人至多一个：部分唯一索引（契约 §5.1）。SQLite 同样支持这种写法。
        conn.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS memory_entities_owner "
            f"ON {entities} (cid) WHERE is_owner"
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_entities_recent ON {entities} (cid, last_seen DESC)"
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_entities_importance "
            f"ON {entities} (cid, importance DESC)"
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {identities} (
                entity_id        uuid        NOT NULL,
                cid              text        NOT NULL,
                platform         text        NOT NULL,
                user_id          text        NOT NULL,
                account_id       text,
                nickname         text,
                nickname_history jsonb       NOT NULL DEFAULT '[]'::jsonb,
                first_seen       timestamptz NOT NULL DEFAULT now(),
                last_seen        timestamptz NOT NULL DEFAULT now(),
                PRIMARY KEY (cid, platform, user_id)
            )
            """
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_identities_entity ON {identities} (cid, entity_id)"
        )
        return
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {entities} (
            entity_id         TEXT    PRIMARY KEY,
            cid               TEXT    NOT NULL,
            type              TEXT    NOT NULL,
            name              TEXT    NOT NULL,
            aliases           TEXT    NOT NULL DEFAULT '[]',
            is_owner          INTEGER NOT NULL DEFAULT 0,
            impression        TEXT,
            importance        INTEGER NOT NULL DEFAULT 50,
            importance_source TEXT    NOT NULL DEFAULT 'default',
            pinned_at         TEXT,
            first_seen        TEXT    NOT NULL,
            last_seen         TEXT    NOT NULL
        )
        """
    )
    conn.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS memory_entities_owner "
        f"ON {entities} (cid) WHERE is_owner"
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS memory_entities_recent ON {entities} (cid, last_seen DESC)"
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS memory_entities_importance "
        f"ON {entities} (cid, importance DESC)"
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {identities} (
            entity_id        TEXT NOT NULL,
            cid              TEXT NOT NULL,
            platform         TEXT NOT NULL,
            user_id          TEXT NOT NULL,
            account_id       TEXT,
            nickname         TEXT,
            nickname_history TEXT NOT NULL DEFAULT '[]',
            first_seen       TEXT NOT NULL,
            last_seen        TEXT NOT NULL,
            PRIMARY KEY (cid, platform, user_id)
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS memory_identities_entity ON {identities} (cid, entity_id)"
    )


# ---------------------------------------------------------------- 004 事实与事件实体


def _v004_facts(conn: Any, ctx: MigrationContext) -> None:
    """事实层（一条 claim，不是 truth）与事件↔实体关联。

    **双时态**（MEMORY.md §5.1）：

    - `valid_from` / `valid_to` 是**世界时间**——这事在现实中何时成立 / 失效；
    - `created_at` / `superseded_at` 是**系统时间**——我们何时记下、何时不再相信。

    **绝不能用系统时间冒充世界时间**：不知道现实失效时间时 `valid_to` 留空，
    只标 `superseded_at`。拿 `now()` 填 `valid_to` 等于伪造现实。
    """
    facts = _table(ctx, "memory_facts")
    links = _table(ctx, "memory_event_entities")
    if _is_full(ctx):
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {facts} (
                fact_id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
                cid              text        NOT NULL,
                subject_id       uuid        NOT NULL,
                predicate        text        NOT NULL,
                object_entity_id uuid,
                object_literal   text,
                confidence       real        NOT NULL,
                source_kind      text        NOT NULL,
                evidence         text,
                source_event_id  uuid,
                updated_by       text        NOT NULL DEFAULT 'extraction',
                valence          real,
                status           text        NOT NULL DEFAULT 'active',
                weight           integer     NOT NULL,
                confirm_count    integer     NOT NULL DEFAULT 0,
                last_reinforced_at timestamptz NOT NULL DEFAULT now(),
                valid_from       timestamptz NOT NULL,
                valid_to         timestamptz,
                superseded_at    timestamptz,
                created_at       timestamptz NOT NULL DEFAULT now(),
                CHECK (object_entity_id IS NOT NULL OR object_literal IS NOT NULL),
                CHECK (status IN ('active', 'superseded', 'retracted')),
                CHECK (source_kind IN ('stated', 'inferred', 'assumed'))
            )
            """
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_facts_subject "
            f"ON {facts} (cid, subject_id, status, predicate)"
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_facts_object ON {facts} (cid, object_entity_id)"
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {links} (
                event_id  uuid NOT NULL,
                entity_id uuid NOT NULL,
                role      text NOT NULL,
                PRIMARY KEY (event_id, entity_id, role)
            )
            """
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_event_entities_entity ON {links} (entity_id)"
        )
        return
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {facts} (
            fact_id          TEXT    PRIMARY KEY,
            cid              TEXT    NOT NULL,
            subject_id       TEXT    NOT NULL,
            predicate        TEXT    NOT NULL,
            object_entity_id TEXT,
            object_literal   TEXT,
            confidence       REAL    NOT NULL,
            source_kind      TEXT    NOT NULL,
            evidence         TEXT,
            source_event_id  TEXT,
            updated_by       TEXT    NOT NULL DEFAULT 'extraction',
            valence          REAL,
            status           TEXT    NOT NULL DEFAULT 'active',
            weight           INTEGER NOT NULL,
            confirm_count    INTEGER NOT NULL DEFAULT 0,
            last_reinforced_at TEXT  NOT NULL,
            valid_from       TEXT    NOT NULL,
            valid_to         TEXT,
            superseded_at    TEXT,
            created_at       TEXT    NOT NULL,
            CHECK (object_entity_id IS NOT NULL OR object_literal IS NOT NULL)
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS memory_facts_subject "
        f"ON {facts} (cid, subject_id, status, predicate)"
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS memory_facts_object ON {facts} (cid, object_entity_id)"
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {links} (
            event_id  TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            role      TEXT NOT NULL,
            PRIMARY KEY (event_id, entity_id, role)
        )
        """
    )
    conn.execute(f"CREATE INDEX IF NOT EXISTS memory_event_entities_entity ON {links} (entity_id)")


# ---------------------------------------------------------------- 005 命中与会话


def _v005_hits_sessions(conn: Any, ctx: MigrationContext) -> None:
    """命中记录（晋升的唯一来源）与记忆侧会话索引。

    `memory_hits` 是**晋升判定的唯一来源**：晋升按 30 天内 `COUNT(DISTINCT hit_on)`；
    只有 `kind=event` 参与晋升。保留 `storage.hits_retention_days` 天（默认 90）。

    `memory_sessions` / `memory_conversations` **不存正文**——原文在 chat 的
    `chat_messages` 与 JSONL 留档，记忆侧只需要索引与时间聚类。
    """
    hits = _table(ctx, "memory_hits")
    sessions = _table(ctx, "memory_sessions")
    conversations = _table(ctx, "memory_conversations")
    if _is_full(ctx):
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {hits} (
                entry_id uuid        NOT NULL,
                cid      text        NOT NULL,
                hit_on   date        NOT NULL,
                hit_at   timestamptz NOT NULL DEFAULT now(),
                PRIMARY KEY (entry_id, hit_at)
            )
            """
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_hits_cid ON {hits} (cid, entry_id, hit_on)"
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {sessions} (
                cid          text        NOT NULL,
                session_id   text        NOT NULL,
                source       text,
                started_at   timestamptz NOT NULL,
                last_active  timestamptz NOT NULL,
                message_count integer    NOT NULL DEFAULT 0,
                PRIMARY KEY (cid, session_id)
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {conversations} (
                conversation_id uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
                cid             text        NOT NULL,
                started_at      timestamptz NOT NULL,
                ended_at        timestamptz NOT NULL,
                message_count   integer     NOT NULL DEFAULT 0,
                computed_at     timestamptz NOT NULL DEFAULT now(),
                covers_upto_id  text
            )
            """
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_conversations_cid "
            f"ON {conversations} (cid, started_at DESC)"
        )
        return
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {hits} (
            entry_id TEXT NOT NULL,
            cid      TEXT NOT NULL,
            hit_on   TEXT NOT NULL,
            hit_at   TEXT NOT NULL,
            PRIMARY KEY (entry_id, hit_at)
        )
        """
    )
    conn.execute(f"CREATE INDEX IF NOT EXISTS memory_hits_cid ON {hits} (cid, entry_id, hit_on)")
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {sessions} (
            cid           TEXT    NOT NULL,
            session_id    TEXT    NOT NULL,
            source        TEXT,
            started_at    TEXT    NOT NULL,
            last_active   TEXT    NOT NULL,
            message_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (cid, session_id)
        )
        """
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {conversations} (
            conversation_id TEXT    PRIMARY KEY,
            cid             TEXT    NOT NULL,
            started_at      TEXT    NOT NULL,
            ended_at        TEXT    NOT NULL,
            message_count   INTEGER NOT NULL DEFAULT 0,
            computed_at     TEXT    NOT NULL,
            covers_upto_id  TEXT
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS memory_conversations_cid "
        f"ON {conversations} (cid, started_at DESC)"
    )


# ---------------------------------------------------------------- 006 语义块


def _v006_chunks(conn: Any, ctx: MigrationContext) -> None:
    """语义块（`raw` 检索的载体）。

    **块自带正文**：保证 `memory_search` 的 `raw` 通路与 lite 库自包含，
    不必回查 chat（`source_ref` 只做溯源、不反查）。

    切块规则：最小单位 = 消息、不切半条；话轮不拆；超长单条单独成块。
    """
    chunks = _table(ctx, "memory_chunks")
    if _is_full(ctx):
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {chunks} (
                chunk_id        uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
                cid             text        NOT NULL,
                session_id      text,
                content         text        NOT NULL,
                source_ref      jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
                message_from    timestamptz NOT NULL,
                message_to      timestamptz,
                message_count   integer     NOT NULL DEFAULT 0,
                embedding       vector({ctx.embedding_dim}),
                embedding_model text,
                created_at      timestamptz NOT NULL DEFAULT now(),
                deleted_at      timestamptz
            )
            """
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_chunks_cid "
            f"ON {chunks} (cid, message_from DESC) WHERE deleted_at IS NULL"
        )
        return
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {chunks} (
            chunk_id        TEXT    PRIMARY KEY,
            cid             TEXT    NOT NULL,
            session_id      TEXT,
            content         TEXT    NOT NULL,
            source_ref      TEXT    NOT NULL DEFAULT '{{}}',
            message_from    TEXT    NOT NULL,
            message_to      TEXT,
            message_count   INTEGER NOT NULL DEFAULT 0,
            embedding_model TEXT,
            created_at      TEXT    NOT NULL,
            deleted_at      TEXT
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS memory_chunks_cid ON {chunks} (cid, message_from DESC)"
    )


# ---------------------------------------------------------------- 007 lite 全文索引


def _v007_lite_fts(conn: Any, ctx: MigrationContext) -> None:
    """lite 专属：`memory_chunks` 的 FTS5 全文索引。

    **只在 lite 建**：full 走 `pg_trgm` / tsvector，不需要 FTS5。

    用 `trigram` 分词器：中文没有空格，标准分词器整段当一个词，查不到子串；
    trigram 按 3 字符切分，能命中任意 3 字及以上的子串（契约 §13）。

    **短词回退由代码负责**（`LiteBackend._search_chunks_like`）：trigram 对 1~2 字无效。
    """
    if _is_full(ctx):
        return  # full 不需要 FTS5
    chunks = _table(ctx, "memory_chunks")
    fts = _table(ctx, "memory_chunks_fts")
    conn.execute(
        f"""
        CREATE VIRTUAL TABLE IF NOT EXISTS {fts} USING fts5(
            chunk_id UNINDEXED,
            content,
            tokenize = 'trigram'
        )
        """
    )
    # 同步触发器：块表是写入的唯一入口，用它维护索引比应用层双写可靠
    conn.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS memory_chunks_ai AFTER INSERT ON {chunks} BEGIN
            INSERT INTO {fts} (chunk_id, content) VALUES (new.chunk_id, new.content);
        END
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS memory_chunks_ad AFTER DELETE ON {chunks} BEGIN
            DELETE FROM {fts} WHERE chunk_id = old.chunk_id;
        END
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS memory_chunks_au AFTER UPDATE OF content ON {chunks} BEGIN
            DELETE FROM {fts} WHERE chunk_id = old.chunk_id;
            INSERT INTO {fts} (chunk_id, content) VALUES (new.chunk_id, new.content);
        END
        """
    )


# ---------------------------------------------------------------- 008 中文全文索引（full）


def _v008_chunks_tsv(conn: Any, ctx: MigrationContext) -> None:
    """full 专属：`memory_chunks.content_tsv` + GIN 索引，用于中文关键词检索。

    **为什么不用 `pg_trgm`**：它默认只对字母数字生成 trigram，中文完全无效
    （2026-12-09 实测 `show_trgm('季度预算')` 返回空数组、`similarity` 恒 0）。

    **为什么不用 PG 侧分词扩展**（zhparser / pg_jieba / pg_bigm）：
    需要用户机器装 PG 扩展，违反「运行时不改代码」；conda-forge 也未必有。
    改为**应用层 jieba 分词 + 存 tsvector**：零扩展依赖，分词质量可控。

    列是普通 `tsvector`（不是生成列）：内容由应用层写入时算好，
    PG 不需要知道中文怎么分词。
    """
    if not _is_full(ctx):
        return  # lite 用 FTS5 trigram，不需要这列
    chunks = _table(ctx, "memory_chunks")
    conn.execute(f"ALTER TABLE {chunks} ADD COLUMN IF NOT EXISTS content_tsv tsvector")
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS memory_chunks_tsv ON {chunks} USING gin (content_tsv)"
    )


# ---------------------------------------------------------------- 009 检索索引


def _v009_retrieval_indexes(conn: Any, ctx: MigrationContext) -> None:
    """full: entries.content_tsv + GIN、entries/chunks HNSW；lite: entries FTS5 trigram。

    refined 检索需要事件向量与总结 / 两周记关键词，但 007 只给 chunks 建了 FTS、
    008 只给 chunks 加了 tsvector，entries 没有关键词索引，HNSW 也从未建过
    （S10 §7.5⑩ 要求建表时建）。

    full 的 `content_tsv` 由应用层 jieba 写入（`tokenize.to_tsvector_text`）：
    本迁移只留空列、建 GIN 与 HNSW；已有 entries 的回填由后端写入路径保证，
    不用 PG 的 `to_tsvector('simple', ...)` 冒充 jieba 结果。

    HNSW 是部分索引（`WHERE embedding IS NOT NULL`）：向量为空的行不进图，
    否则空向量会让索引构建慢且无意义；向量搜索本来就不该返回空向量行。
    MMR 需要候选向量时由搜索路径单独 SELECT `embedding`，不靠索引。
    """
    entries = _table(ctx, "memory_entries")
    chunks = _table(ctx, "memory_chunks")
    if _is_full(ctx):
        conn.execute(f"ALTER TABLE {entries} ADD COLUMN IF NOT EXISTS content_tsv tsvector")
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_entries_tsv ON {entries} USING gin (content_tsv)"
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_entries_hnsw ON {entries} "
            f"USING hnsw (embedding vector_cosine_ops) WHERE embedding IS NOT NULL"
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS memory_chunks_hnsw ON {chunks} "
            f"USING hnsw (embedding vector_cosine_ops) WHERE embedding IS NOT NULL"
        )
        return
    fts = _table(ctx, "memory_entries_fts")
    conn.execute(
        f"""
        CREATE VIRTUAL TABLE IF NOT EXISTS {fts} USING fts5(
            entry_id UNINDEXED,
            content,
            tokenize = 'trigram'
        )
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS memory_entries_ai AFTER INSERT ON {entries} BEGIN
            INSERT INTO {fts} (entry_id, content) VALUES (new.entry_id, new.content);
        END
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS memory_entries_ad AFTER DELETE ON {entries} BEGIN
            DELETE FROM {fts} WHERE entry_id = old.entry_id;
        END
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS memory_entries_au AFTER UPDATE OF content ON {entries} BEGIN
            DELETE FROM {fts} WHERE entry_id = old.entry_id;
            INSERT INTO {fts} (entry_id, content) VALUES (new.entry_id, new.content);
        END
        """
    )
    # 已有条目回填：触发器只管之后写入，旧行若无 FTS 就搜不到。
    conn.execute(
        f"INSERT INTO {fts} (entry_id, content) "
        f"SELECT entry_id, content FROM {entries} "
        f"WHERE deleted_at IS NULL AND entry_id NOT IN (SELECT entry_id FROM {fts})"
    )


# ---------------------------------------------------------------- 010 kind 收紧


def _v010_kind_enum(conn: Any, ctx: MigrationContext) -> None:
    """收紧 `memory_entries.kind`:去掉旧称 `digest` 与不再写入的 `compact`。

    记忆库现在只产出两种条目:`event`(事件)与 `fortnightly_journal`(两周记)。
    compact 摘要只留在会话历史(chat 的 `chat_messages`),不再进记忆库
    (2026-12-20 定:已有事件,多一份总结只增维护成本与误解)。

    full 的 CHECK 是建表时的内联约束,只能重建;lite 本来没有 kind CHECK,无需动表。
    收紧前先确认没有旧值行:有就报错,不静默丢数据。
    """
    if not _is_full(ctx):
        return
    table = _table(ctx, "memory_entries")
    row = conn.execute(
        f"SELECT count(*) FROM {table} WHERE kind IN ('digest', 'compact')"
    ).fetchone()
    if row and int(row[0]):
        raise RuntimeError(f"memory_entries 仍有 {row[0]} 条 kind=digest/compact,先人工处理再迁移")
    conn.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS memory_entries_kind_check")
    conn.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT memory_entries_kind_check"
        " CHECK (kind IN ('event', 'fortnightly_journal'))"
    )


MIGRATIONS: tuple[MemoryMigration, ...] = (
    MemoryMigration(1, "library", _v001_library),
    MemoryMigration(2, "entries", _v002_entries),
    MemoryMigration(3, "entities", _v003_entities),
    MemoryMigration(4, "facts", _v004_facts),
    MemoryMigration(5, "hits_sessions", _v005_hits_sessions),
    MemoryMigration(6, "chunks", _v006_chunks),
    MemoryMigration(7, "lite_fts", _v007_lite_fts),
    MemoryMigration(8, "chunks_tsv", _v008_chunks_tsv),
    MemoryMigration(9, "retrieval_indexes", _v009_retrieval_indexes),
    MemoryMigration(10, "kind_enum", _v010_kind_enum),
)

# 最新结构版本（= MAX(version)；不另存一份 schema_version，避免两个真相）
LATEST_VERSION = max(m.version for m in MIGRATIONS)


__all__ = [
    "CORE_TABLES",
    "LATEST_VERSION",
    "MIGRATIONS",
    "MemoryMigration",
    "MigrationContext",
]
