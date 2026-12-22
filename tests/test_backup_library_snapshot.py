"""S10 T16.5：记忆库级快照（backup/library_snapshot.py，full + lite）。

守的契约：

- 只备份单个记忆库，产物在 `<data>/backups/memory/`，带元信息；
- 在线快照（full 走 pg_dump --schema、lite 走 SQLite backup API），不用停库；
- 恢复要求应用停止（instance.lock），覆盖后内容回到快照时刻；
- 保留策略每库留最近 N 份；
- 位置只由记忆模块回答（memory.library_location）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from aris.backup import library_snapshot
from aris.infra import paths
from aris.memory.backends.base import EntryRow
from aris.memory.backends.lite import LiteBackend
from aris.memory.library import layout, upgrade
from aris.memory.migrations import MigrationContext

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
CID = "c1"


def _pg_available() -> bool:
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def data_env(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    return tmp_path


def _lite_library(library_id: str):
    path = layout.sqlite_path(library_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    backend = LiteBackend(path)
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.execute(
        "INSERT OR IGNORE INTO memory_library (library_id, name, backend, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (library_id, "测试库", "lite", NOW.isoformat(), NOW.isoformat()),
    )
    backend._conn.commit()
    return backend


def _entry(backend, content: str) -> str:
    entry_id = str(uuid.uuid4())
    backend.insert_entries(
        [
            EntryRow(
                entry_id=entry_id,
                cid=CID,
                preset="mid",
                kind="event",
                content=content,
                occurred_from=NOW,
                last_reinforced_at=NOW,
                schema_version="v1",
            )
        ]
    )
    backend._conn.commit()
    return entry_id


def _contents(backend) -> list[str]:
    # 同一时刻写入的行顺序不保证,统一排序后再比
    return sorted(entry.content for entry in backend.fetch_entries(CID))


def test_lite_snapshot_list_restore_prune(data_env) -> None:
    library_id = str(uuid.uuid4())
    backend = _lite_library(library_id)
    try:
        _entry(backend, "快照前")
        first = library_snapshot.snapshot_library(library_id)
        assert first.path.exists()
        assert first.backend == "lite"
        _entry(backend, "快照后")
        assert _contents(backend) == ["快照前", "快照后"]

        listed = library_snapshot.list_snapshots(library_id)
        assert [item.path for item in listed] == [first.path]

        # 先验证恢复(把「快照后」丢掉),再做保留策略
        backend.close()
        library_snapshot.restore_snapshot(library_id, first.path)
        restored = _lite_library(library_id)
        try:
            assert _contents(restored) == ["快照前"]
        finally:
            restored.close()

        # 再打两份,保留策略只留最近 2 份
        library_snapshot.snapshot_library(library_id)
        library_snapshot.snapshot_library(library_id)
        library_snapshot.prune_snapshots(keep=2, library_id=library_id)
        assert len(library_snapshot.list_snapshots(library_id)) == 2
    finally:
        backend.close()


def test_snapshot_rejects_foreign_package(data_env, tmp_path) -> None:
    library_id = str(uuid.uuid4())
    _lite_library(library_id).close()
    outsider = tmp_path / "outside.sqlite"
    outsider.write_bytes(b"not a snapshot")
    with pytest.raises(library_snapshot.SnapshotError):
        library_snapshot.restore_snapshot(library_id, outsider)


@pytest.mark.skipif(not _pg_available(), reason="PostgreSQL 未运行（先 aris db start）")
def test_full_snapshot_restore(data_env) -> None:
    from aris.memory.backends.full import FullBackend
    from aris.store.db import connect

    conn = connect()
    library_id = str(uuid.uuid4())
    schema = layout.schema_name(library_id)
    conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    conn.commit()
    upgrade.run(conn, MigrationContext(backend="full", embedding_dim=384, schema=schema))
    conn.execute(
        f'INSERT INTO "{schema}".memory_library (library_id, name, backend) VALUES (%s, %s, %s)',
        (library_id, "测试库", "full"),
    )
    backend = FullBackend(conn, schema)
    _entry(backend, "快照前")
    conn.commit()
    try:
        first = library_snapshot.snapshot_library(library_id)
        assert first.backend == "full"
        _entry(backend, "快照后")
        conn.commit()
        assert len(_contents(backend)) == 2
        conn.commit()  # 释放本用例查询持有的锁,否则 DROP SCHEMA 会等
        library_snapshot.restore_snapshot(library_id, first.path)
        restored = FullBackend(conn, schema)
        assert _contents(restored) == ["快照前"]
    finally:
        conn.rollback()
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.commit()
        conn.close()
