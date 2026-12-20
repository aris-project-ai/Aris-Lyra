"""记忆后端协议：full（PG + pgvector）与 lite（SQLite + FTS5）共用这一套接口。

契约要求（`MEMORY.md` §4.7）：**工具面、内容语义、注入规则、权重/衰减、总结流程完全一致**，
只在存储与检索实现上不同。所以接口按**调用场景**分组，不按表分——
上层（检索 / 注入 / 抽取 / 维护）只认这些方法，不关心底下是什么库。

## 约定

- **所有方法都要 `cid`**：记忆按角色分区，没有全局查询；
- **时间一律传 aware `datetime`**（UTC）；后端自己决定怎么落库；
- **返回值是普通 dict / dataclass**，不暴露驱动的行对象；
- **不在这里做衰减**：`w_eff` 一律由 `memory.decay` 算（两后端共用一份算法）；
- **写方法不自己提交事务**：事务边界归调用方（抽取要「一个事务写一批」）。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class EntryRow:
    """一条记忆条目（事件 / compact / 两周记）。

    时区三列：`occurred_from` 是 UTC 时刻；`occurred_from_tz` 是 IANA 名；
    `occurred_from_off` 是当时的偏移（秒）。**三者缺一不可**——
    `timestamptz` 在库里只存 UTC，本地时区不另存就永远丢了。
    """

    entry_id: str
    cid: str
    preset: str
    kind: str
    content: str
    occurred_from: datetime
    occurred_to: datetime | None = None
    occurred_from_tz: str | None = None
    occurred_from_off: int | None = None
    occurred_to_tz: str | None = None
    occurred_to_off: int | None = None
    brief: str | None = None
    mood: str | None = None
    importance: float | None = None
    weight: int = 128
    hit_count: int = 0
    last_reinforced_at: datetime | None = None
    session_id: str | None = None
    source_ref: dict[str, Any] = field(default_factory=dict)
    schema_version: str = ""
    pinned_at: datetime | None = None
    visibility: str = "normal"
    stale: bool = False
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None
    deleted_at: datetime | None = None
    embedding: tuple[float, ...] | None = None
    embedding_model: str | None = None


@dataclass(frozen=True)
class EntityRow:
    """一个实体（身份）。**不是人物卡**——有没有卡由查询现算。

    `attrs` 已移除（全仓零使用、无定义）。用户的结构化备注走 `impression`。
    """

    entity_id: str
    cid: str
    type: str
    name: str
    aliases: list[str] = field(default_factory=list)
    is_owner: bool = False
    impression: str | None = None
    importance: int = 50
    importance_source: str = "default"
    pinned_at: datetime | None = None
    first_seen: datetime | None = None
    last_seen: datetime | None = None


@dataclass(frozen=True)
class FactRow:
    """一条事实（claim，不是 truth）。

    双时态：`valid_from` / `valid_to` 是世界时间，`created_at` / `superseded_at` 是系统时间。
    **不知道现实失效时间时 `valid_to` 留空**，绝不能拿 `now()` 冒充。
    """

    fact_id: str
    cid: str
    subject_id: str
    predicate: str
    confidence: float
    source_kind: str
    weight: int
    valid_from: datetime
    object_entity_id: str | None = None
    object_literal: str | None = None
    evidence: str | None = None
    source_event_id: str | None = None
    updated_by: str = "extraction"
    valence: float | None = None
    status: str = "active"
    confirm_count: int = 0
    last_reinforced_at: datetime | None = None
    valid_to: datetime | None = None
    superseded_at: datetime | None = None
    created_at: datetime | None = None


@dataclass(frozen=True)
class ChunkRow:
    """一个语义块（`raw` 检索的载体）。块**自带正文**，不反查 chat。"""

    chunk_id: str
    cid: str
    content: str
    message_from: datetime
    session_id: str | None = None
    source_ref: dict[str, Any] = field(default_factory=dict)
    message_to: datetime | None = None
    message_count: int = 0
    embedding_model: str | None = None
    created_at: datetime | None = None
    embedding: tuple[float, ...] | None = None


@dataclass(frozen=True)
class ConversationRow:
    """一个大会话段（时间聚类的结果）。**不存正文**。"""

    conversation_id: str
    cid: str
    started_at: datetime
    ended_at: datetime
    message_count: int = 0
    computed_at: datetime | None = None
    covers_upto_id: str | None = None


class MemoryBackend(ABC):
    """记忆后端的协议。两套实现：`FullBackend`（PG）/ `LiteBackend`（SQLite）。

    方法按**调用场景**分组，不按表分——上层不需要知道底下有几张表。
    """

    backend: str

    # ------------------------------------------------------------ 生命周期

    @abstractmethod
    def close(self) -> None:
        """释放连接 / 关库（幂等）。"""

    # ------------------------------------------------------------ 条目读写

    @abstractmethod
    def insert_entries(self, entries: list[EntryRow]) -> list[str]:
        """批量插入条目，返回各自 `entry_id`。**不提交事务**。"""

    @abstractmethod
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
        """按条件取条目（**不做排序策略**，排序归上层）。

        `w_eff` 不能建索引，所以这里是「先过滤成小候选集」的那一步：
        调用方给时间 / kind / preset 条件，别指望全表算分。
        """

    @abstractmethod
    def get_entry(self, cid: str, entry_id: str) -> EntryRow | None:
        """按 id 取一条（已删除的也返回，调用方自己看 `deleted_at`）。"""

    @abstractmethod
    def patch_entry(self, cid: str, entry_id: str, /, **fields: Any) -> bool:
        """只改给定字段（`preset` / `weight` / `visibility` / `pinned_at` / `stale` 等）。

        返回是否命中。**不接受改 `entry_id` / `cid`**（那会破坏分区）。
        """

    @abstractmethod
    def soft_delete_entry(self, cid: str, entry_id: str, when: datetime) -> bool:
        """软删除（置 `deleted_at`）。**原文永不级联**。"""

    @abstractmethod
    def hard_delete_entry(self, cid: str, entry_id: str) -> bool:
        """硬删除（真删行）。只删提炼物，不动 chat 原文。"""

    @abstractmethod
    def purge_extraction(self, cid: str, extract_key: str) -> int:
        """删掉同一段对话上一次抽取的产物（重试幂等，`MEMORY.md` §8）。

        只删 `source_ref.extract_key` 相同的事件、它们的事件↔实体关联，
        以及 `source_event_id` 指向这些事件且 `updated_by='extraction'` 的事实
        （模型 / 用户改过的事实保留）。返回删掉的事件条数。
        """

    @abstractmethod
    def link_event_entities(self, event_id: str, links: list[tuple[str, str]]) -> None:
        """写事件↔实体关联：`(entity_id, role)`，role = subject / object / place。"""

    # ------------------------------------------------------------ 命中与晋升

    @abstractmethod
    def record_hits(self, cid: str, entry_ids: list[str], hit_at: datetime) -> int:
        """记录一次真实命中（写 `memory_hits` + 累加 `hit_count` / 重置时��）。

        **只有真实检索命中才调这里**：兜底检索 / 随机回忆 / 维护会话都不算。
        晋升也在这条路径里判定（见 `promote_if_ready`）。
        """

    @abstractmethod
    def distinct_hit_days(
        self, cid: str, entry_id: str, *, since: datetime, until: datetime
    ) -> int:
        """某条在窗口内被命中的**不同自然日**数（晋升判定的输入）。"""

    @abstractmethod
    def promote_entry(self, cid: str, entry_id: str, *, preset: str, weight: int) -> bool:
        """晋升：改 `preset` 与基准 `weight`（**不动 `last_reinforced_at`**）。"""

    # ------------------------------------------------------------ 实体与事实

    @abstractmethod
    def upsert_entity(self, entity: EntityRow) -> str:
        """按 `entity_id` upsert 一个实体，返回 id。"""

    @abstractmethod
    def get_entity(self, cid: str, entity_id: str) -> EntityRow | None:
        """按 id 取实体。"""

    @abstractmethod
    def find_entities_by_name(
        self, cid: str, name: str, *, types: tuple[str, ...] | None = None, limit: int = 5
    ) -> list[EntityRow]:
        """按名字 / 别名精确匹配（归一化后）。**不做向量消歧**——那是上层的事。"""

    @abstractmethod
    def list_entities(
        self,
        cid: str,
        *,
        with_card_only: bool = False,
        min_importance: int | None = None,
        limit: int | None = None,
    ) -> list[EntityRow]:
        """列实体。

        `with_card_only=True` 时只返回**有卡**的实体（有事实 或 有直接对话）——
        这正是契约说的「卡是派生的、由查询现算」，不是存字段。
        """

    @abstractmethod
    def insert_fact(self, fact: FactRow) -> str:
        """插入一条事实，返回 `fact_id`。"""

    @abstractmethod
    def active_facts(
        self,
        cid: str,
        *,
        subject_id: str | None = None,
        predicates: tuple[str, ...] | None = None,
        limit: int | None = None,
    ) -> list[FactRow]:
        """取生效中的事实：`status=active` 且 `(valid_to IS NULL OR valid_to > now)`。

        `superseded_at` **不参与过滤**——它只用于审计与回溯。
        """

    @abstractmethod
    def supersede_fact(self, cid: str, fact_id: str, *, when: datetime) -> int:
        """把一条事实标 `superseded` + `superseded_at`，返回受影响行数。

        **不填 `valid_to`**——那是世界时间，不知道就不写（契约硬约束）。
        """

    @abstractmethod
    def get_fact(self, cid: str, fact_id: str) -> FactRow | None:
        """按 id 取一条事实（含已 superseded 的，用于更正与审计）。"""

    @abstractmethod
    def confirm_fact(self, cid: str, fact_id: str, *, when: datetime) -> bool:
        """事实再次被确认：`confirm_count += 1`、重置 `last_reinforced_at`（§5.2）。"""

    @abstractmethod
    def reassign_facts(self, cid: str, from_entity: str, to_entity: str) -> int:
        """实体合并：把事实的主体 / 对象从旧实体改绑到 canonical，返回改动的行数。"""

    @abstractmethod
    def reassign_identities(self, cid: str, from_entity: str, to_entity: str) -> int:
        """实体合并：把平台身份改绑到 canonical（`MEMORY.md` §5.3 第 4 步）。"""

    @abstractmethod
    def reassign_event_entities(self, from_entity: str, to_entity: str) -> int:
        """实体合并：把事件↔实体关联改绑到 canonical（重复的丢）。"""

    @abstractmethod
    def delete_entity(self, cid: str, entity_id: str) -> bool:
        """删掉被合并的实体行（只在该实体的引用都已改绑后调用）。"""

    @abstractmethod
    def list_identities(self, cid: str, entity_id: str | None = None) -> list[dict[str, Any]]:
        """列平台身份（可限定实体）；用于合并时的来源标注与昵称提示。

        每项至少含 `platform` / `account_id` / `user_id` / `nickname`。
        """

    # ------------------------------------------------------------ 语义块

    @abstractmethod
    def insert_chunks(self, chunks: list[ChunkRow]) -> list[str]:
        """批量插入语义块，返回各自 `chunk_id`。"""

    @abstractmethod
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
        """事件向量近邻检索，返回 `(条目, 距离)`。**lite 实现应抛 NotImplementedError**。"""

    @abstractmethod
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
        """条目关键词检索，返回 `(条目, 分数)`（full jieba+tsvector，lite FTS5）。"""

    @abstractmethod
    def fetch_chunks(
        self,
        cid: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = None,
    ) -> list[ChunkRow]:
        """按时间列原文块（不写库；memory_chunks 工具用）。"""

    @abstractmethod
    def search_chunks_by_vector(
        self,
        cid: str,
        vector: list[float],
        *,
        limit: int = 10,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[ChunkRow, float]]:
        """向量近邻检索，返回 `(块, 距离)` 升序。**lite 实现应抛 NotImplementedError**。"""

    @abstractmethod
    def search_chunks_by_keyword(
        self,
        cid: str,
        query: str,
        *,
        limit: int = 10,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[tuple[ChunkRow, float]]:
        """关键词检索，返回 `(块, 分数)`。

        full 用 `pg_trgm` / tsvector；lite 用 FTS5 + trigram 分词（短词回退 LIKE）。
        **禁止裸 `LIKE '%词%'` 全表扫**（角色笔记例外，那是另一个模块）。
        """

    # ------------------------------------------------------------ 会话与大会话

    @abstractmethod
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
        """更新记忆侧的会话索引（**不存正文**）。"""

    @abstractmethod
    def replace_conversations(
        self, cid: str, conversations: list[ConversationRow], *, computed_at: datetime
    ) -> int:
        """整体替换该 cid 的大会话分段（**按需重算、幂等**）。"""

    @abstractmethod
    def list_conversations(self, cid: str, *, limit: int = 50) -> list[ConversationRow]:
        """按时间倒序列大会话段。"""

    # ------------------------------------------------------------ 身份解析

    @abstractmethod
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
        """建立 / 更新「平台身份 → 实体」的映射。

        主键是 `(cid, platform, user_id)`——**昵称不是标识**：
        有人把昵称改成别人的名字，不能因此合并成同一个人。
        """

    @abstractmethod
    def resolve_identity(self, cid: str, *, platform: str, user_id: str) -> str | None:
        """平台身份 → `entity_id`。解析不到返回 `None`（**不兜底**）。

        契约原文写「按 `last_seen` 兜底」，但那样会**把 A 的话记到 B 头上**，
        比忘记更糟。正确做法是新建实体（见 `service.resolve_speaker`）。
        """


__all__ = [
    "ChunkRow",
    "ConversationRow",
    "EntityRow",
    "EntryRow",
    "FactRow",
    "MemoryBackend",
]
