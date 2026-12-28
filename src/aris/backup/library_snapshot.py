"""记忆库级快照(部分备份):只备份 / 恢复一个记忆库。

为什么放 backup 而不是 memory(`AGENTS` §6):备份是 backup 的职责,
memory 只回答「库在哪」(总线服务 `memory.library_location`)。

- **full 库**:`pg_dump -Fc --schema=mem_<id12>`(在线一致快照,不用停库;
  外部 PG 同样只做逻辑导出,复用 `store.external` 的版本前提与二进制定位);
- **lite 库**:SQLite backup API(在线一致,含 WAL);
- 产物:`<data>/backups/memory/<library_id>-<时间戳>.{dump,sqlite}` + 同名 `.json` 元信息;
- 恢复是危险操作:要求应用已停止(`instance.lock`),默认双确认;
- 保留策略:每库最近 N 份(默认 5)。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, cast

from loguru import logger

from aris.core.bus.memory import library_location as bus_memory_library_location
from aris.core.bus.store import connect as bus_store_connect

from ..infra import instance_lock, paths
from ..store import external

SNAPSHOT_DIR = "memory"
DEFAULT_KEEP = 5


class SnapshotError(RuntimeError):
    """快照或恢复失败(源库不动)。"""


@dataclass(frozen=True)
class SnapshotInfo:
    """一份库级快照。"""

    path: Path
    library_id: str
    backend: str
    created_at: datetime
    size_bytes: int
    notes: str = ""


def snapshots_dir() -> Path:
    """`<data>/backups/memory/`。"""
    return paths.data_root() / "backups" / SNAPSHOT_DIR


def _location(library_id: str) -> dict[str, Any]:
    """库的物理位置(记忆模块的服务;模块关掉时明确报错)。"""

    if not bus_memory_library_location.bound:
        raise SnapshotError("记忆模块不可用,无法定位记忆库")
    return bus_memory_library_location(library_id)


def _snapshot_sqlite(source: Path, target: Path) -> None:
    """在线一致地复制一个 SQLite 库(含 WAL 里已提交的内容)。"""
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()


def snapshot_library(library_id: str, *, notes: str = "", keep: int = DEFAULT_KEEP) -> SnapshotInfo:
    """给一个记忆库打快照;返回快照信息(并顺手清理超出保留数的旧份)。"""
    location = _location(library_id)
    directory = snapshots_dir()
    directory.mkdir(parents=True, exist_ok=True)
    # 微秒进名字:同一秒内连打多份也不能互相覆盖
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backend = str(location["backend"])
    if backend == "lite":
        target = directory / f"{library_id}-{stamp}.sqlite"
        _snapshot_sqlite(Path(str(location["sqlite_path"])), target)
    else:
        target = directory / f"{library_id}-{stamp}.dump"
        result = external.dump_external(target=target, schema=str(location["schema"]))
        if result.kind == external.DB_BACKUP_NONE or result.path is None:
            raise SnapshotError(result.detail or "pg_dump 失败,记忆库未备份")
    info = SnapshotInfo(
        path=target,
        library_id=library_id,
        backend=backend,
        created_at=datetime.now(UTC),
        size_bytes=target.stat().st_size,
        notes=notes,
    )
    _write_meta(info)
    logger.success(f"记忆库快照完成:{target.name}({info.size_bytes} 字节)")
    prune_snapshots(keep=keep, library_id=library_id)
    return info


def _meta_path(package: Path) -> Path:
    return package.with_suffix(package.suffix + ".json")


def _write_meta(info: SnapshotInfo) -> None:
    _meta_path(info.path).write_text(
        json.dumps(
            {
                "library_id": info.library_id,
                "backend": info.backend,
                "created_at": info.created_at.isoformat(),
                "size_bytes": info.size_bytes,
                "notes": info.notes,
            },
            ensure_ascii=False,
        ),
        "utf-8",
    )


def list_snapshots(library_id: str | None = None) -> list[SnapshotInfo]:
    """列快照(新的在前);没有元信息文件的包不认(不知道属于哪个库)。"""
    directory = snapshots_dir()
    if not directory.is_dir():
        return []
    items: list[SnapshotInfo] = []
    for package in directory.iterdir():
        if package.suffix not in (".dump", ".sqlite") or not package.is_file():
            continue
        meta = _meta_path(package)
        if not meta.is_file():
            continue
        try:
            data = json.loads(meta.read_text("utf-8"))
        except OSError, json.JSONDecodeError:
            continue
        if library_id is not None and data.get("library_id") != library_id:
            continue
        items.append(
            SnapshotInfo(
                path=package,
                library_id=str(data.get("library_id") or ""),
                backend=str(data.get("backend") or ""),
                created_at=datetime.fromisoformat(data["created_at"])
                if data.get("created_at")
                else datetime.fromtimestamp(package.stat().st_mtime, UTC),
                size_bytes=int(data.get("size_bytes") or package.stat().st_size),
                notes=str(data.get("notes") or ""),
            )
        )
    return sorted(items, key=lambda item: item.created_at, reverse=True)


def prune_snapshots(*, keep: int = DEFAULT_KEEP, library_id: str | None = None) -> list[Path]:
    """每库只留最近 `keep` 份,返回删掉的包。"""
    removed: list[Path] = []
    libraries = {item.library_id for item in list_snapshots(library_id)} if library_id else None
    if libraries is None:
        libraries = {item.library_id for item in list_snapshots()}
    for lib in libraries:
        items = list_snapshots(lib)
        for stale in items[max(keep, 1) :]:
            _meta_path(stale.path).unlink(missing_ok=True)
            stale.path.unlink(missing_ok=True)
            removed.append(stale.path)
    return removed


def restore_snapshot(library_id: str, package: str | Path) -> dict[str, Any]:
    """用快照覆盖一个记忆库。危险操作:要求应用已停止(持 instance.lock)。

    - full:删掉目标 schema 再 `pg_restore`;
    - lite:覆盖 SQLite 文件(连带清 `-wal` / `-shm`)。
    """
    path = Path(package).resolve()
    directory = snapshots_dir().resolve()
    if not path.is_file() or directory not in path.parents:
        raise SnapshotError(f"快照必须来自 {directory}:{package}")
    metas = {item.path.resolve(): item for item in list_snapshots(library_id)}
    info = metas.get(path)
    if info is None:
        raise SnapshotError(f"该快照不属于记忆库 {library_id}")
    handle = instance_lock.acquire()
    if handle is None:
        raise SnapshotError("应用正在运行(instance.lock 被占用),先停止再恢复")
    lock = cast(IO[str], instance_lock.held_handle(handle))
    try:
        location = _location(library_id)
        if str(location["backend"]) == "lite":
            target = Path(str(location["sqlite_path"]))
            for suffix in ("-wal", "-shm"):
                Path(str(target) + suffix).unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            _snapshot_sqlite(path, target)
        else:
            schema = str(location["schema"])
            with bus_store_connect() as conn, conn.transaction():
                # 有别的连接持有锁时宁可报错，也不无限等
                conn.execute("SET LOCAL lock_timeout = '30s'")
                conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            external.restore_external(path)
        logger.success(f"已从快照恢复记忆库:{library_id}")
        return {"library_id": library_id, "backend": info.backend, "from": str(path)}
    finally:
        lock.close()


__all__ = [
    "DEFAULT_KEEP",
    "SNAPSHOT_DIR",
    "SnapshotError",
    "SnapshotInfo",
    "list_snapshots",
    "prune_snapshots",
    "restore_snapshot",
    "snapshot_library",
    "snapshots_dir",
]
