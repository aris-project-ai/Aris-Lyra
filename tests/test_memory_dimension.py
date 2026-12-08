"""S10：**维度必须活**——代码里不许锁定任何 embedding 维度。

这一组测试不检查「代码里有没有 384 这个数字」（静态检查防不住：确实有合法的
模型适配场景会写具体数字）。它检查的是**行为**：

- 同一个建库流程，喂 384 就建 384 宽，喂 768 就建 768 宽；
- 宽度与库元信息里记的 `embedding_dim` 一致；
- 两者对不上时**必须报错**，不能静默写入；
- 拿不到维度时**报错**，不许猜一个默认值。

任何把维度写死成常量的实现都会挂在这些断言上。
"""

from __future__ import annotations

import uuid

import pytest

from aris.memory.library import layout, upgrade
from aris.memory.library.meta import BACKEND_FULL
from aris.memory.migrations import MigrationContext


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001 —— 探测失败视为未运行
        return False


requires_pg = pytest.mark.skipif(
    not _pg_available(), reason="PostgreSQL 未运行（先 aris db start）"
)


# ---------------------------------------------------------------- 静态约束


def test_no_dimension_constant_in_memory_module() -> None:
    """记忆模块的**代码**里不许出现维度字面量（注释与文档字符串除外）。

    这是弱一点的守卫：只扫模块级常量赋值与函数默认参数，不做全量字面量扫描
    （全量扫会误伤 `vector(384)` 这种测试夹具）。真正的保证是下面那些行为测试。
    """
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "aris" / "memory"
    offenders: list[str] = []
    pattern = re.compile(r"^(EMBEDDING_DIM|DIMENSION|VECTOR_DIM|DEFAULT_DIM)\w*\s*=\s*\d+")
    for path in root.rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.match(line.strip()):
                offenders.append(f"{path.relative_to(root)}:{number}: {line.strip()}")
    assert offenders == [], f"记忆模块出现维度常量：{offenders}"


def test_fallback_dimension_is_gone() -> None:
    """`inference.embed` 不许有「兜底维度」常量（拿不到就该报错）。"""
    from aris.inference import embed

    assert not hasattr(embed, "FALLBACK_DIMENSION")


# ---------------------------------------------------------------- 行为：维度是活的


@pytest.mark.parametrize("dim", [384, 768, 1024, 1536])
@requires_pg
def test_table_width_follows_requested_dimension(dim: int) -> None:
    """喂多少维就建多宽——同一套代码，四个不同维度都要成立。"""
    from aris.store.db import connect
    from aris.store.vector import table_dimension

    conn = connect()
    library_id = str(uuid.uuid4())
    schema = layout.schema_name(library_id)
    try:
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema}", public')
        upgrade.run(conn, MigrationContext(backend=BACKEND_FULL, embedding_dim=dim))
        assert table_dimension(conn, "memory_entries", schema=schema) == dim
        conn.execute("RESET search_path")
    finally:
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.commit()
        conn.close()


@requires_pg
def test_two_libraries_can_have_different_dimensions() -> None:
    """两个库各绑不同维度的模型，互不影响（这是「不锁 384」的实质）。"""
    from aris.store.db import connect
    from aris.store.vector import table_dimension

    conn = connect()
    made: list[str] = []
    try:
        for dim in (384, 768):
            schema = layout.schema_name(str(uuid.uuid4()))
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            conn.commit()
            with conn.cursor() as cur:
                cur.execute(f'SET search_path TO "{schema}", public')
            upgrade.run(conn, MigrationContext(backend=BACKEND_FULL, embedding_dim=dim))
            assert table_dimension(conn, "memory_entries", schema=schema) == dim
            conn.execute("RESET search_path")
            made.append(schema)
        # 两个 schema 同时存在，宽度各自正确
        assert table_dimension(conn, "memory_entries", schema=made[0]) == 384
        assert table_dimension(conn, "memory_entries", schema=made[1]) == 768
    finally:
        for schema in made:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.commit()
        conn.close()


@requires_pg
def test_mismatched_vector_length_is_rejected() -> None:
    """宽度不符的向量**必须被数据库拒绝**，不能静默截断或填充。"""
    from aris.store.db import connect

    conn = connect()
    schema = layout.schema_name(str(uuid.uuid4()))
    try:
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema}", public')
        upgrade.run(conn, MigrationContext(backend=BACKEND_FULL, embedding_dim=384))
        # 塞一个 768 维向量进去：必须报错
        with pytest.raises(Exception) as excinfo:
            conn.execute(
                "INSERT INTO memory_entries (cid, preset, kind, content, occurred_from,"
                " schema_version, embedding) VALUES (%s, %s, %s, %s, now(), %s,"
                " array_fill(0.1::real, ARRAY[768])::vector)",
                ("c", "mid", "event", "x", "v1"),
            )
        conn.rollback()
        assert "dimension" in str(excinfo.value).lower()
    finally:
        conn.execute("RESET search_path")
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.commit()
        conn.close()


# ---------------------------------------------------------------- 元信息与库宽度一致


def test_library_meta_does_not_assume_any_dimension() -> None:
    """`LibraryMeta.embedding_dim` 可缺省（lite 就是 None），不预设 384。"""
    from aris.memory.library.meta import LibraryMeta

    lite = LibraryMeta(library_id=str(uuid.uuid4()), name="x", backend="lite")
    assert lite.embedding_dim is None
    assert lite.identity() is None


def test_lite_backend_never_writes_a_vector_column() -> None:
    """lite 没有向量列——所以它**根本不该**关心维度。"""
    import sqlite3
    import tempfile
    from pathlib import Path

    from aris.memory.migrations import MigrationContext

    conn = sqlite3.connect(Path(tempfile.mkdtemp()) / "t.sqlite")
    upgrade.run(conn, MigrationContext(backend="lite", embedding_dim=1536))
    columns = {row[1] for row in conn.execute("PRAGMA table_info(memory_entries)")}
    assert "embedding" not in columns
    conn.close()
