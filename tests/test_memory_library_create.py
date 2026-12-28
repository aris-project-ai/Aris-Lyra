"""S10 T20 补口：新建记忆库（lite 建文件 / full 建 schema）。"""

from __future__ import annotations

from contextlib import closing

import pytest

from aris.core.bus.inference.embed import identity as bus_inference_embed_identity
from aris.core.bus.memory.libraries import create as bus_memory_libraries_create
from aris.infra import paths
from aris.memory.library import create, discovery, layout
from support.marks import requires_pg


def test_create_lite_library(tmp_path, monkeypatch) -> None:
    """lite：建文件、跑迁移、写自描述行，列库能看见。"""
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    info = create.create_library("验收新库", "memory-lite")
    library_id = info["library_id"]
    assert info["backend"] == "lite"
    path = layout.sqlite_path(library_id)
    assert path.is_file()

    metas = discovery.list_all_libraries(conn=None)
    assert library_id in {meta.library_id for meta in metas}


def test_create_library_rejects_unknown_backend() -> None:
    with pytest.raises(ValueError):
        create.create_library("x", "unknown")


@requires_pg
def test_create_full_library_binds_embedding_identity() -> None:
    """full：建 schema、维度来自模型身份，失败不留脏 schema。"""
    from aris.store.db import connect

    identity = bus_inference_embed_identity()
    with closing(connect()) as conn:
        info = create.create_library("full 新库", "memory", conn=conn)
        library_id = info["library_id"]
        schema = layout.schema_name(library_id)
        try:
            row = conn.execute(
                f'SELECT backend, embedding_model, embedding_dim FROM "{schema}".memory_library'
            ).fetchone()
            assert row[0] == "full"
            assert row[1] == identity["model"]
            assert int(row[2]) == int(identity["dimension"])
        finally:
            conn.rollback()
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            conn.commit()


def test_create_service_registered() -> None:

    assert bus_memory_libraries_create.bound
