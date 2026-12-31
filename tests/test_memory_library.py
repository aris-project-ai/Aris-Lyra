"""S10 T2/T3：记忆库元信息、物理位置推导、逐库迁移与探测。

守的是这几件事：

- 物理位置**只由 `library_id` 推导**（不设全局注册表）；
- `library_id` 是**安全边界**（拼 schema 名与文件路径，校验不严就是目录穿越）；
- 迁移**逐库**执行，不用全局 `store_schema_migrations`；重跑幂等、改名报错；
- 探测「已初始化」靠现查（不存 `initialized` 字段），缺库 = `None` 而不是异常；
- lite 与 full 两套方言都能建表（SQLite 不认 `uuid` / `timestamptz` / `now()`）。
"""

from __future__ import annotations

import uuid

import pytest

from aris.memory.library import discovery, layout, upgrade
from aris.memory.library.meta import BACKEND_FULL, BACKEND_LITE, LibraryMeta
from aris.memory.migrations import LATEST_VERSION, MIGRATIONS, MigrationContext
from support.sqlite import open_sqlite


def _new_id() -> str:
    return str(uuid.uuid4())


def _lite_conn(tmp_path, library_id: str):
    """建一个空的 lite 库连接（WAL + 关闭同步，见 support/sqlite.py）。"""
    return open_sqlite(tmp_path / f"{library_id}.sqlite")


def _prepare_lite(tmp_path, library_id: str, *, name: str = "测试库"):
    """建好结构并写入 `memory_library` 一行，返回连接。"""
    conn = _lite_conn(tmp_path, library_id)
    upgrade.run(conn, MigrationContext(backend=BACKEND_LITE, embedding_dim=0))
    conn.execute(
        "INSERT INTO memory_library (library_id, name, backend, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (library_id, name, BACKEND_LITE, "2026-12-08T02:00:00", "2026-12-08T02:00:00"),
    )
    conn.commit()
    return conn


# ---------------------------------------------------------------- 位置推导


def test_schema_name_uses_first_12_hex() -> None:
    lid = _new_id()
    assert layout.schema_name(lid) == f"mem_{lid.replace('-', '')[:12]}"


def test_sqlite_path_uses_full_id() -> None:
    lid = _new_id()
    path = layout.sqlite_path(lid)
    assert path.name == f"{lid}.sqlite"
    assert path.parent.name == layout.LIBRARIES_DIR


def test_lite_id_roundtrip() -> None:
    """lite 文件名是完整 id，可以反推。"""
    lid = _new_id()
    assert layout.id_from_sqlite(layout.sqlite_path(lid)) == lid


def test_schema_id_is_only_partial() -> None:
    """schema 名只有前 12 位，**反推不到完整 id**——这正是必须读库内那一行的原因。"""
    lid = _new_id()
    partial = layout.id_from_schema(layout.schema_name(lid))
    assert partial is not None
    assert partial != lid
    assert lid.replace("-", "").startswith(partial)


@pytest.mark.parametrize(
    "bad",
    [
        "../../etc/passwd",
        "mem_abc123",
        "",
        "   ",
        "fef3fc830e44",
        "not-a-uuid",
        "476BCBE6-443C-42AA-9520-3217E088C41E",  # 大写不算规范
        "476bcbe6-443c-42aa-9520-3217e088c41ex",  # 多余字符
    ],
)
def test_invalid_library_id_rejected(bad: str) -> None:
    """`library_id` 拼进 schema 名与文件路径，**必须严格校验**（目录穿越 / 注入）。"""
    with pytest.raises(layout.LibraryPathError):
        layout.validate_library_id(bad)


def test_qualified_paths_are_injected_safely() -> None:
    """带 schema 的表引用也要各自校验，不给注入留口子。"""
    from aris.store.vector import VectorError, qualified

    assert qualified("memory_entries") == '"memory_entries"'
    assert qualified("memory_entries", "mem_abc123") == '"mem_abc123"."memory_entries"'
    with pytest.raises(VectorError):
        qualified("t", "mem.a")
    with pytest.raises(VectorError):
        qualified("t", "a.b.c")


# ---------------------------------------------------------------- 迁移


def test_lite_migrations_apply_in_order(tmp_path) -> None:
    lid = _new_id()
    conn = _lite_conn(tmp_path, lid)
    ctx = MigrationContext(backend=BACKEND_LITE, embedding_dim=0)
    applied = upgrade.run(conn, ctx)
    assert applied == [m.id for m in MIGRATIONS]
    assert upgrade.current_version(conn, ctx) == LATEST_VERSION


def test_migrations_are_idempotent(tmp_path) -> None:
    lid = _new_id()
    conn = _lite_conn(tmp_path, lid)
    ctx = MigrationContext(backend=BACKEND_LITE, embedding_dim=0)
    upgrade.run(conn, ctx)
    assert upgrade.run(conn, ctx) == []
    assert not upgrade.needs_upgrade(conn, ctx)


def test_lite_ddl_has_no_pg_only_types(tmp_path) -> None:
    """SQLite 不认 `uuid` / `timestamptz` / `now()`——建表成功即证明分支正确。"""
    lid = _new_id()
    conn = _lite_conn(tmp_path, lid)
    upgrade.run(conn, MigrationContext(backend=BACKEND_LITE, embedding_dim=0))
    columns = {row[1] for row in conn.execute("PRAGMA table_info(memory_entries)")}
    assert "embedding" not in columns, "lite 不该有向量列"
    assert "occurred_from" in columns


def test_drift_detected_on_renamed_migration(tmp_path, monkeypatch) -> None:
    """历史迁移被改名 → 快速失败（迁移不可改写）。"""
    from aris.memory.migrations import MemoryMigration

    lid = _new_id()
    conn = _lite_conn(tmp_path, lid)
    ctx = MigrationContext(backend=BACKEND_LITE, embedding_dim=0)
    upgrade.run(conn, ctx)

    renamed = (
        MemoryMigration(1, "renamed", MIGRATIONS[0].up),
        *MIGRATIONS[1:],
    )
    monkeypatch.setattr(upgrade, "MIGRATIONS", renamed)
    with pytest.raises(upgrade.MigrationDriftError):
        upgrade.pending_versions(conn, ctx)


# ---------------------------------------------------------------- 探测


def test_probe_reads_meta(tmp_path) -> None:
    lid = _new_id()
    _prepare_lite(tmp_path, lid).close()
    meta = discovery.probe_lite(tmp_path / f"{lid}.sqlite")
    assert meta is not None
    assert meta.library_id == lid
    assert meta.name == "测试库"
    assert meta.backend == BACKEND_LITE


def test_probe_missing_file_returns_none(tmp_path) -> None:
    """缺库 = `uninitialized`，**不抛异常**（不是错误）。"""
    assert discovery.probe_lite(tmp_path / "nope.sqlite") is None


def test_probe_incomplete_schema_returns_none(tmp_path) -> None:
    """核心表不齐 = 未初始化（不存 `initialized` 字段，现查）。"""
    lid = _new_id()
    conn = _lite_conn(tmp_path, lid)
    conn.execute("CREATE TABLE memory_library (library_id TEXT PRIMARY KEY)")
    conn.commit()
    conn.close()
    assert discovery.probe_lite(tmp_path / f"{lid}.sqlite") is None


def test_discover_requires_valid_id() -> None:
    with pytest.raises(layout.LibraryPathError):
        discovery.discover("../../x")


def test_lite_has_no_embedding_identity() -> None:
    """lite 不绑 embedding 模型（没有向量）。"""
    meta = LibraryMeta(library_id=_new_id(), name="x", backend=BACKEND_LITE)
    assert meta.identity() is None
    assert meta.is_lite and not meta.is_full


def test_full_identity_requires_all_three() -> None:
    """full 的模型身份要 provider + model + revision 齐全（§12.1）。"""
    lid = _new_id()
    partial = LibraryMeta(
        library_id=lid, name="x", backend=BACKEND_FULL, embedding_provider="local"
    )
    assert partial.identity() is None
    complete = LibraryMeta(
        library_id=lid,
        name="x",
        backend=BACKEND_FULL,
        embedding_provider="local",
        embedding_model="granite-r2",
        embedding_revision="r1",
        embedding_dim=384,
    )
    assert complete.identity() == ("local", "granite-r2", "r1")


def test_lite_dirs_created_idempotently(tmp_path, monkeypatch) -> None:
    """lite 目录只在真要写库时创建（首次启动不建任何东西）。"""
    from aris.infra import paths as paths_mod

    monkeypatch.setattr(paths_mod, "memory_dir", lambda: tmp_path / "memory")
    first = layout.ensure_lite_dirs()
    assert set(first) == {layout.LIBRARIES_DIR, layout.MEDIA_DIR}
    assert layout.ensure_lite_dirs() == []


def test_row_to_meta_normalizes_lite_time_strings() -> None:
    """lite 的时间列是 TEXT，full 是 timestamptz：meta 层统一成 datetime，列库排序才不会炸。"""
    from datetime import datetime

    from aris.memory.library.meta import row_to_meta

    meta = row_to_meta(
        {
            "library_id": _new_id(),
            "name": "lite",
            "backend": BACKEND_LITE,
            "created_at": "2026-12-01T00:00:00+08:00",
            "updated_at": "2026-12-02T00:00:00+08:00",
        }
    )
    assert isinstance(meta.created_at, datetime)
    assert isinstance(meta.updated_at, datetime)
    assert meta.created_at.year == 2026
