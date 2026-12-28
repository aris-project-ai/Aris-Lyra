"""知识库建表迁移（import 本模块即登记，由 `store.migrate` 统一执行）。

表结构定案见 docs/forAiDoc/KNOWLEDGE-BASE.md 5.2：

- 两张表：`knowledge_docs`（文档级，记 hash / mtime / 状态）+
  `knowledge_chunks`（块级，含向量列）；
- 增量策略是 **content hash 幂等 + 软删重建**，故删除一律走 `deleted_at`；
- **向量维度取自当前 embedding 模型**（`inference.embed.dimension`），建表时写进 `vector(N)`；
  **代码里不写死任何维度**——维度是模型的身份，不是项目常量（换模型 = 重建该表 + 重摄入）；
- `knowledge_chunks` **冗余 source_path / title**：检索只查这一张表即可返回
  可引用信息，不必 join（引用标识是知识库的存在意义，D3 定案）。
"""

from __future__ import annotations

from typing import Any

from aris.core.bus.inference.embed import dimension as bus_inference_embed_dimension

from ..store.migrate import Migration, register

DOCS_TABLE = "knowledge_docs"
CHUNKS_TABLE = "knowledge_chunks"
IDENTITY_TABLE = "knowledge_embedding_identity"
OWNER = "knowledge"


def embedding_dimension() -> int:
    """当前 embedding 的维度（不加载模型，经总线问 inference）。

    维度是模型属性，拿不到就报可操作错误，不设兜底默认值、不回落到已退役的
    `store.embedding.get_provider()`。
    """

    if not bus_inference_embed_dimension.bound:
        raise RuntimeError(
            "推理模块未装配或 embedding 未配置：请先运行 `aris serve` "
            "或 `aris inference models add` 安装模型"
        )
    dimension = bus_inference_embed_dimension()
    if not dimension:
        raise RuntimeError("拿不到 embedding 维度：请检查已安装的 embedding 模型")
    return int(dimension)


def _create_docs(conn: Any) -> None:
    """文档表 + 「同一路径只允许一个活跃版本」的部分唯一索引。"""
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {DOCS_TABLE} (
            doc_id       uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
            source_path  text        NOT NULL,
            title        text        NOT NULL DEFAULT '',
            content_hash text        NOT NULL,
            byte_size    bigint      NOT NULL DEFAULT 0,
            source_mtime timestamptz,
            chunk_count  integer     NOT NULL DEFAULT 0,
            meta         jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
            ingested_at  timestamptz NOT NULL DEFAULT now(),
            deleted_at   timestamptz
        )
        """
    )
    conn.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {DOCS_TABLE}_path_active_uniq "
        f"ON {DOCS_TABLE} (source_path) WHERE deleted_at IS NULL"
    )


def _create_chunks(conn: Any) -> None:
    """块表（含向量列）+ 检索常用索引。"""
    dimension = embedding_dimension()
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {CHUNKS_TABLE} (
            chunk_id     bigserial   PRIMARY KEY,
            doc_id       uuid        NOT NULL REFERENCES {DOCS_TABLE}(doc_id)
                                     ON DELETE CASCADE,
            chunk_index  integer     NOT NULL,
            source_path  text        NOT NULL,
            title        text        NOT NULL DEFAULT '',
            heading_path text        NOT NULL DEFAULT '',
            content      text        NOT NULL,
            content_hash text        NOT NULL,
            char_count   integer     NOT NULL,
            embedding    vector({dimension}) NOT NULL,
            meta         jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
            created_at   timestamptz NOT NULL DEFAULT now(),
            deleted_at   timestamptz
        )
        """
    )
    conn.execute(f"CREATE INDEX IF NOT EXISTS {CHUNKS_TABLE}_doc_id_idx ON {CHUNKS_TABLE} (doc_id)")
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS {CHUNKS_TABLE}_active_idx ON {CHUNKS_TABLE} (deleted_at)"
    )


def _add_identity_columns(conn: Any) -> None:
    """给块表补模型身份列（`MEMORY.md` §12.1：库绑定 provider + model + revision + 维度）。

    **为什么必须记身份而不能只记维度**：同维度不同模型也不可互换——向量空间由
    模型 / 版本 / 量化 / 训练数据共同决定，混用会静默变差。只比维度会漏掉这一类。
    """
    conn.execute(f"ALTER TABLE {CHUNKS_TABLE} ADD COLUMN IF NOT EXISTS embedding_provider text")
    conn.execute(f"ALTER TABLE {CHUNKS_TABLE} ADD COLUMN IF NOT EXISTS embedding_model text")
    conn.execute(f"ALTER TABLE {CHUNKS_TABLE} ADD COLUMN IF NOT EXISTS embedding_revision text")
    conn.execute(f"ALTER TABLE {CHUNKS_TABLE} ADD COLUMN IF NOT EXISTS embedding_dim integer")
    # 身份三列一起查：换模型后按它筛出「旧模型的块」（重建 / 清理用）
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS {CHUNKS_TABLE}_embedding_model_idx "
        f"ON {CHUNKS_TABLE} (embedding_model)"
    )


def _create_identity_table(conn: Any) -> None:
    """库级绑定：这个知识库当前用哪个模型算向量。

    一行（`id = 1`）足够：知识库是单库单模型（`MEMORY.md` §12.1 的口径），
    多库是记忆侧的 schema 级隔离，不在同一张表里表达。
    """
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {IDENTITY_TABLE} (
            id                  smallint    PRIMARY KEY DEFAULT 1 CHECK (id = 1),
            embedding_provider  text        NOT NULL,
            embedding_model     text        NOT NULL,
            embedding_revision  text        NOT NULL DEFAULT '',
            embedding_dim       integer     NOT NULL,
            bound_at            timestamptz NOT NULL DEFAULT now()
        )
        """
    )


register(
    [
        Migration(OWNER, 1, "create knowledge_docs", _create_docs),
        Migration(OWNER, 2, "create knowledge_chunks", _create_chunks),
        Migration(OWNER, 3, "add embedding identity columns", _add_identity_columns),
        Migration(OWNER, 4, "create knowledge_embedding_identity", _create_identity_table),
    ]
)
