"""外部 PostgreSQL 的逻辑备份（S5a）。

契约见 `docs/process/v1.0.0-plan.md` §3.4「外部 PostgreSQL」。

- **绝不停、不打包别人的库**：外部 PG 只做 `pg_dump -Fc` 逻辑导出；
- **版本前提**：`pg_dump` 主版本必须 ≥ 服务端主版本；拿不到匹配版本就退化为
  「不备份数据库」，manifest 记 `db_backup: none`，**不静默放过**；
- 恢复走 `pg_restore --clean --if-exists`，只恢复**用户确认的目标库**。

外部实例的判定：`ARIS_PG_DSN` 环境变量指向非本机、或 `PgSource` 不是 `PROJECT`。
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger

from .pgenv import PgEnv, PgSource, detect

# manifest 里 `db_backup` 的取值
DB_BACKUP_PG_DUMP = "pg_dump"
DB_BACKUP_NONE = "none"

# 导出 / 恢复的耗时上限（秒）：外部库可能很大，但不应该无限等
DUMP_TIMEOUT = 600.0


@dataclass(frozen=True)
class DbDumpResult:
    """一次逻辑导出的结果。"""

    kind: str  # pg_dump / none
    path: Path | None
    server_major: str | None
    dump_major: str | None
    detail: str = ""


def is_external(env: PgEnv | None = None) -> bool:
    """当前实例是否外部 PG（不是本项目 bootstrap 的便携实例）。"""
    target = env or detect()
    if target.source is PgSource.ENV:
        return True
    dsn = target.dsn
    return "127.0.0.1" not in dsn and "localhost" not in dsn


def _major(version: str | None) -> str | None:
    """版本串取主版本号（`18.6` → `18`）。"""
    if not version:
        return None
    return version.split(".", 1)[0]


def _pg_dump_binary(env: PgEnv) -> Path | None:
    """找到可用的 `pg_dump`（优先实例自带，其次 PATH）。"""
    if env.bin_dir is not None:
        candidate = env.bin_dir / "pg_dump"
        if candidate.is_file():
            return candidate
    found = shutil.which("pg_dump")
    return Path(found) if found else None


def _server_major(env: PgEnv) -> str | None:
    """读服务端主版本（连不上返回 None）。"""
    try:
        import psycopg

        with psycopg.connect(env.dsn) as conn, conn.cursor() as cur:
            cur.execute("SHOW server_version")
            row = cur.fetchone()
            return _major(row[0] if row else None)
    except Exception as exc:  # noqa: BLE001 —— 探测失败不该炸备份
        logger.warning(f"读取 PostgreSQL 版本失败：{exc}")
        return None


def _dump_major(binary: Path) -> str | None:
    """读 `pg_dump` 的主版本。"""
    try:
        proc = subprocess.run(
            [str(binary), "--version"], capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    # 输出形如 "pg_dump (PostgreSQL) 18.6"
    parts = proc.stdout.strip().split()
    return _major(parts[-1]) if parts else None


def dump_external(
    env: PgEnv | None = None, *, target: Path, schema: str | None = None
) -> DbDumpResult:
    """把外部库导出成 `db.dump`（`pg_dump -Fc`）。

    版本不匹配 / 找不到 `pg_dump` 时返回 `kind=none`，由调用方在 manifest 里记
    `db_backup: none` 并向用户明示「数据库未备份」。
    """
    target_env = env or detect()
    server_major = _server_major(target_env)
    binary = _pg_dump_binary(target_env)
    if binary is None:
        return DbDumpResult(
            kind=DB_BACKUP_NONE,
            path=None,
            server_major=server_major,
            dump_major=None,
            detail="找不到 pg_dump，数据库未备份（请自行处理）",
        )
    dump_major = _dump_major(binary)
    if server_major and dump_major and int(dump_major) < int(server_major):
        return DbDumpResult(
            kind=DB_BACKUP_NONE,
            path=None,
            server_major=server_major,
            dump_major=dump_major,
            detail=f"pg_dump {dump_major} 低于服务端 {server_major}，数据库未备份（请自行处理）",
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    command = [str(binary), "-Fc", "-f", str(target)]
    if schema:
        # 只导一个 schema(记忆库级快照):不打包别人的库
        command.append(f"--schema={schema}")
    command.append(target_env.dsn)
    proc = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=DUMP_TIMEOUT,
        check=False,
    )
    if proc.returncode != 0:
        logger.warning(f"pg_dump 失败：{proc.stderr.strip()[:400]}")
        return DbDumpResult(
            kind=DB_BACKUP_NONE,
            path=None,
            server_major=server_major,
            dump_major=dump_major,
            detail=f"pg_dump 失败，数据库未备份：{proc.stderr.strip()[:200]}",
        )
    logger.info(f"已导出外部库到 {target}（pg_dump {dump_major}，服务端 {server_major}）")
    return DbDumpResult(
        kind=DB_BACKUP_PG_DUMP,
        path=target,
        server_major=server_major,
        dump_major=dump_major,
    )


def restore_external(dump: Path, env: PgEnv | None = None) -> None:
    """把 `db.dump` 恢复进目标库（`--clean --if-exists`，会先清同名对象）。"""
    target_env = env or detect()
    binary = _pg_dump_binary(target_env)
    if binary is None:
        raise RuntimeError("找不到 pg_restore，无法恢复外部库")
    restore = binary.with_name("pg_restore")
    if not restore.is_file():
        found = shutil.which("pg_restore")
        if not found:
            raise RuntimeError("找不到 pg_restore，无法恢复外部库")
        restore = Path(found)
    proc = subprocess.run(
        [str(restore), "--clean", "--if-exists", "-d", target_env.dsn, str(dump)],
        capture_output=True,
        text=True,
        timeout=DUMP_TIMEOUT,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pg_restore 失败：{proc.stderr.strip()[:400]}")


def manifest_fields(result: DbDumpResult) -> dict[str, Any]:
    """写进 manifest 的字段（§3.4）。"""
    return {
        "db_backup": result.kind,
        "db_server_major": result.server_major,
        "db_dump_major": result.dump_major,
        "db_backup_detail": result.detail,
    }


__all__ = [
    "DB_BACKUP_NONE",
    "DB_BACKUP_PG_DUMP",
    "DUMP_TIMEOUT",
    "DbDumpResult",
    "dump_external",
    "is_external",
    "manifest_fields",
    "restore_external",
]
