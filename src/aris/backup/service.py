"""备份 / 恢复服务（S3）。

流程（`docs/process/v1.0.0-plan.md` §3.4）：

备份：freeze → 停库 → 打包 → 起库 → thaw → 写 manifest + sha256 旁车
恢复：校验 manifest → 运行态拒绝 → 恢复前快照 → 解包到临时目录 → 原子替换 → 自检 → 失败回滚

两条限制：
- **恢复必须停应用 / 停库**（完全覆盖，无法安全 merge）；
- **CLI 在应用运行时**默认拒绝备份（可用 `force` 承担不一致风险），恢复永远拒绝。
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loguru import logger

from .. import __version__
from ..infra import paths
from .archive import (
    ALWAYS_EXCLUDED,
    REBUILDABLE_PATHS,
    compression_of,
    create_archive,
    extract_archive,
    pick_compression,
)
from .manifest import MANIFEST_NAME, check_versions
from .models import (
    COMPRESSION_ZSTD,
    FORMAT_VERSION,
    BackupError,
    BackupInfo,
    BackupResult,
    Manifest,
    RestoreResult,
    backup_filename,
)

ProgressFn = Callable[[str, int, int], None]

# 备份 / 恢复各阶段超时（秒）；drain 与停库分别计时
_DEFAULT_TIMEOUT = 60.0


@dataclass
class BackupConfig:
    """`backup.toml` 的可调参数。"""

    backup_dir: str = ""
    compression: str = COMPRESSION_ZSTD
    timeout_seconds: float = _DEFAULT_TIMEOUT


def _load_config() -> BackupConfig:
    """读 `backup.toml`（缺失用默认值）。"""
    from ..infra.toml import load_config

    return load_config(BackupConfig(), "backup.toml")


# ---------------------------------------------------------------------------
# 目录与清单
# ---------------------------------------------------------------------------


def backups_dir(data_dir: Path | None = None) -> Path:
    """备份目录（`<data>/backups/`，可按 `backup.toml` 的 `backup_dir` 覆盖）。"""
    root = data_dir or paths.data_root()
    configured = _load_config().backup_dir
    if not configured:
        return root / "backups"
    candidate = Path(configured).expanduser()
    return candidate if candidate.is_absolute() else root / candidate


def list_backups(data_dir: Path | None = None) -> list[BackupInfo]:
    """列出备份目录下的全部包（按创建时间倒序）。"""
    directory = backups_dir(data_dir)
    if not directory.is_dir():
        return []
    infos: list[BackupInfo] = []
    for path in list(directory.glob("*.tar.zst")) + list(directory.glob("*.tar.gz")):
        info = _read_info(path)
        if info is not None:
            infos.append(info)
    return sorted(infos, key=lambda item: item.created_at, reverse=True)


def _cached_manifest(path: Path) -> Manifest:
    """读 manifest，并用旁车 `.manifest.json` 缓存。

    列表页每次都要 manifest，但解压整个备份包（可能几十 MB）只为了读一个小 JSON
    太慢（实测进入备份页卡住数秒）。缓存按「包大小 + mtime」失效，包换了自动重读。
    """
    cache = path.with_name(path.name + ".manifest.json")
    try:
        stat = path.stat()
        if cache.is_file():
            raw = json.loads(cache.read_text(encoding="utf-8"))
            if (
                isinstance(raw, dict)
                and raw.get("_size") == stat.st_size
                and raw.get("_mtime") == int(stat.st_mtime)
            ):
                payload = {k: v for k, v in raw.items() if not k.startswith("_")}
                return Manifest.from_dict(payload)
    except OSError, ValueError, BackupError:
        pass  # 缓存坏了就重读，不报错

    manifest = read_package_manifest(path)
    try:
        stat = path.stat()
        payload = manifest.to_dict() | {"_size": stat.st_size, "_mtime": int(stat.st_mtime)}
        cache.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        logger.debug(f"写 manifest 缓存失败（{cache}）：{exc}")
    return manifest


def _read_info(path: Path) -> BackupInfo | None:
    """从 manifest 拼一份列表条目；坏包跳过并记 warning。"""
    try:
        manifest = _cached_manifest(path)
    except BackupError as exc:
        logger.warning(f"跳过无法识别的备份 {path.name}：{exc}")
        return None
    return BackupInfo(
        name=path.name,
        path=path,
        size_bytes=path.stat().st_size,
        created_at=manifest.created_at,
        app_version=manifest.app_version,
        cfid=manifest.cfid,
        full=manifest.full,
        notes=manifest.notes,
        format_version=manifest.format_version,
    )


def read_package_manifest(package: Path) -> Manifest:
    """从压缩包里只取出 `manifest.json` 解析（不解整包）。"""
    import io
    import tarfile

    if not package.is_file():
        raise BackupError(f"备份包不存在：{package}")
    compression = compression_of(package)

    raw_tar: bytes | None = None
    if compression == COMPRESSION_ZSTD:
        import subprocess

        proc = subprocess.run(["zstd", "-d", "-c", str(package)], capture_output=True, check=False)
        if proc.returncode != 0:
            raise BackupError(f"解压失败：{proc.stderr.decode(errors='replace')[:200]}")
        raw_tar = proc.stdout
    else:
        import gzip

        with gzip.open(package, "rb") as handle:
            raw_tar = handle.read()

    with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:") as tar:
        member = next(
            (
                item
                for item in tar.getmembers()
                if Path(item.name).name == MANIFEST_NAME and item.isfile()
            ),
            None,
        )
        if member is None:
            raise BackupError("备份包里没有 manifest.json")
        source = tar.extractfile(member)
        if source is None:
            raise BackupError("manifest.json 读取失败")
        payload = source.read()
    import json

    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupError(f"manifest 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise BackupError("manifest 顶层不是对象")
    return Manifest.from_dict(data)


# ---------------------------------------------------------------------------
# 备份
# ---------------------------------------------------------------------------


def _schema_version() -> int | None:
    """当前程序认识的数据库 schema 版本（迁移登记表的最大版本）。"""
    try:
        from ..store.migrate import registry

        versions = [migration.version for migration in registry()]
        return max(versions) if versions else None
    except Exception:  # noqa: BLE001 —— 拿不到就记 None（manifest 允许缺失）
        return None


def _current_cfid(root: Path) -> str:
    """当前配置档 cfid（S4 之前固定 normalconfig）。"""
    active = root / "config" / "active"
    if active.is_file():
        value = active.read_text(encoding="utf-8").strip()
        if value:
            return value
    return "normalconfig"


def _database_running() -> bool:
    """便携 PG 是否在跑（探测失败按未运行处理）。"""
    try:
        from ..store.bootstrap import is_running
        from ..store.pgenv import detect

        env = detect()
        return bool(env.installed and is_running(env))
    except Exception:  # noqa: BLE001
        return False


def _database_lifecycle() -> tuple[Callable[[], bool], Callable[[bool], None]]:
    """返回 (停库, 起库) 两个动作；停库前记录原本是否在跑，起库时按需恢复。"""
    from ..store.bootstrap import is_running, start, stop
    from ..store.pgenv import detect

    was_running = {"value": False}

    def _stop_db() -> bool:
        env = detect()
        if not (env.installed and is_running(env)):
            return False
        was_running["value"] = True
        # 先关连接池再停库：池里的连接会让 pg_ctl stop 等不到（§3.7 / §3.4）
        try:
            from ..core import call

            call("store.pool_close")
        except Exception as exc:  # noqa: BLE001 —— 关池失败不阻断停库
            logger.warning(f"备份前关闭连接池失败：{exc}")
        stop(env)
        return True

    def _start_db(*, restore: bool) -> None:
        if restore and was_running["value"]:
            start(detect())

    return _stop_db, _start_db


def create_backup(
    *,
    full: bool = False,
    notes: str = "",
    force: bool = False,
    data_dir: Path | None = None,
    progress: ProgressFn | None = None,
) -> BackupResult:
    """打一份备份包（`force=True` 表示应用在跑时仍要打，包可能不一致）。"""
    root = data_dir or paths.data_root()
    config = _load_config()
    start_time = time.monotonic()
    running = _database_running()
    if running and not force:
        raise BackupError(
            "数据库正在运行，直接打包可能得到不一致的数据。"
            "请用应用内备份（WebUI / GUI），或先停应用；确知风险时可加 --force"
        )

    excluded = () if full else REBUILDABLE_PATHS
    exclude_all = (*excluded, *ALWAYS_EXCLUDED)
    compression = pick_compression(config.compression)
    stamp = datetime.now(UTC)
    cfid = _current_cfid(root)
    directory = backups_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    output = _unique_package_path(directory, backup_filename(__version__, stamp, cfid, compression))

    # 外部 PG 只做逻辑导出：绝不停别人的库、不打包对方的 pgdata（§3.4）
    from ..store.external import DB_BACKUP_NONE, dump_external, is_external, manifest_fields

    external = is_external()
    db_fields: dict[str, Any] = {}
    dump_path: Path | None = None

    stop_db, start_db = _database_lifecycle()
    stopped = False
    try:
        if running and external:
            if progress:
                progress("导出外部数据库", 0, 0)
            _emit_freeze(reason="backup")
            dump_result = dump_external(target=root.parent / f".{root.name}.db.dump")
            db_fields = manifest_fields(dump_result)
            dump_path = dump_result.path
            if dump_result.kind == DB_BACKUP_NONE:
                logger.warning(dump_result.detail)
            _emit_thaw(reason="backup")
        elif running:
            if force:
                logger.warning("数据库正在运行：本次未停库，数据一致性不保证（--force）")
            else:
                if progress:
                    progress("等待安全停止", 0, 0)
                _emit_freeze(reason="backup")
                stopped = stop_db()
    except Exception:
        if stopped:
            start_db(restore=True)
            _emit_thaw(reason="backup")
        raise

    try:
        file_count, total_bytes, digest = _pack(root, output, compression, exclude_all, progress)
        if dump_path is not None and dump_path.is_file():
            _append_file(output, dump_path, compression)
    except Exception:
        if stopped:
            start_db(restore=True)
        _emit_thaw(reason="backup")
        raise
    finally:
        if stopped:
            start_db(restore=True)
        _emit_thaw(reason="backup")
        if dump_path is not None:
            dump_path.unlink(missing_ok=True)

    manifest = Manifest(
        format_version=FORMAT_VERSION,
        created_at=stamp.isoformat(timespec="seconds"),
        app_version=__version__,
        db_schema_version=_schema_version(),
        platform=platform.system().lower(),
        arch=platform.machine().lower(),
        cfid=cfid,
        full=full,
        excluded=excluded,
        compression=compression,
        file_count=file_count,
        total_bytes=total_bytes,
        notes=notes,
        contains_secrets=True,  # <data>/ 里有 secrets.toml
        payload_sha256=digest,
    )
    _rewrite_with_manifest(output, manifest, compression, extra=db_fields)
    _write_checksum(output)

    return BackupResult(
        path=output,
        info=BackupInfo(
            name=output.name,
            path=output,
            size_bytes=output.stat().st_size,
            created_at=manifest.created_at,
            app_version=manifest.app_version,
            cfid=manifest.cfid,
            full=manifest.full,
            notes=manifest.notes,
            format_version=manifest.format_version,
        ),
        duration_s=time.monotonic() - start_time,
        excluded=excluded,
    )


def _unique_package_path(directory: Path, filename: str) -> Path:
    """同一秒内多次备份不覆盖：`x.tar.zst` → `x-2.tar.zst` → `x-3.tar.zst`。

    恢复前快照与用户刚打的包经常落在同一秒，重名会覆盖掉要恢复的那个包。
    """
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem, suffix = _split_archive_name(filename)
    index = 2
    while True:
        candidate = directory / f"{stem}-{index}{suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def _split_archive_name(filename: str) -> tuple[str, str]:
    """把 `a.tar.zst` 拆成 (`a`, `.tar.zst`)。"""
    for suffix in (".tar.zst", ".tar.gz"):
        if filename.endswith(suffix):
            return filename[: -len(suffix)], suffix
    return filename, ""


def _emit_freeze(*, reason: str) -> None:
    """发 `system.freeze`：各模块自行 drain（当前无订阅者，将来自动生效）。"""
    from ..core import emit

    emit("system.freeze", {"reason": reason})


def _emit_thaw(*, reason: str) -> None:
    """发 `system.thaw`：各模块恢复接收新任务。"""
    from ..core import emit

    emit("system.thaw", {"reason": reason})


def _pack(
    root: Path,
    output: Path,
    compression: str,
    excluded: tuple[str, ...],
    progress: ProgressFn | None,
) -> tuple[int, int, str]:
    """打包并报阶段进度。"""
    if progress:
        progress("打包", 0, 0)
    file_count, total_bytes, digest = create_archive(
        root,
        output,
        compression=compression,
        excluded=excluded,
        on_progress=(lambda done, total: progress("打包", done, total)) if progress else None,
    )
    if progress:
        progress("打包", total_bytes, total_bytes)
    return file_count, total_bytes, digest


def _rewrite_with_manifest(
    output: Path,
    manifest: Manifest,
    compression: str,
    *,
    extra: dict[str, Any] | None = None,
) -> None:
    """把 manifest.json 加进归档根（解包到临时目录 → 补文件 → 重新压缩）。

    `extra` 是附加字段（如外部 PG 的 `db_backup` 与版本），合并进 manifest。
    """
    import tempfile

    staging = Path(tempfile.mkdtemp(prefix="aris-manifest-add-"))
    try:
        restored = staging / "payload"
        restored.mkdir()
        extract_archive(output, restored, compression=compression)
        payload = manifest.to_dict()
        if extra:
            payload.update(extra)
        (restored / MANIFEST_NAME).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        output.unlink()
        rewritten = output.with_name(output.name + ".tmp")
        create_archive(restored, rewritten, compression=compression, excluded=())
        rewritten.replace(output)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _append_file(output: Path, extra: Path, compression: str) -> None:
    """把一个额外文件（如 `db.dump`）加进归档根。"""
    import tempfile

    staging = Path(tempfile.mkdtemp(prefix="aris-extra-"))
    try:
        payload = staging / "payload"
        payload.mkdir()
        extract_archive(output, payload, compression=compression)
        shutil.copy2(extra, payload / extra.name)
        output.unlink()
        rewritten = output.with_name(output.name + ".tmp")
        create_archive(payload, rewritten, compression=compression, excluded=())
        rewritten.replace(output)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _manifest_json(manifest: Manifest) -> str:
    """manifest 的 JSON 文本（写包内用）。"""
    import json

    return json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2) + "\n"


def _write_checksum(output: Path) -> None:
    """写旁车 `<包名>.sha256`。"""
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_name(output.name + ".sha256").write_text(
        f"{digest}  {output.name}\n", encoding="utf-8"
    )


def _read_checksum(package: Path) -> str | None:
    """读旁车校验（没有返回 None）。"""
    path = package.with_name(package.name + ".sha256")
    if not path.is_file():
        return None
    parts = path.read_text(encoding="utf-8").split()
    return parts[0] if parts else None


# ---------------------------------------------------------------------------
# 恢复
# ---------------------------------------------------------------------------


def restore_backup(
    package: Path,
    *,
    data_dir: Path | None = None,
    progress: ProgressFn | None = None,
) -> RestoreResult:
    """从备份包完全覆盖恢复。

    调用方负责交互确认（CLI 问 y/N，WebUI 两次确认）。
    """
    root = data_dir or paths.data_root()
    start_time = time.monotonic()
    manifest = read_package_manifest(package)
    errors, warnings = check_versions(manifest, current_schema=_schema_version())
    if errors:
        raise BackupError("；".join(errors))

    if _database_running():
        raise BackupError("数据库正在运行：恢复要求应用与 PG 停止（完全覆盖，不做增量）")
    if _app_running(root):
        raise BackupError("应用正在运行（存在 instance.lock）：请先停止应用再恢复")

    checksum = _read_checksum(package)
    if checksum:
        actual = hashlib.sha256(package.read_bytes()).hexdigest()
        if actual != checksum:
            raise BackupError("备份包 sha256 与旁车校验不一致，已放弃恢复")
    else:
        warnings.append("缺少 .sha256 旁车，未做完整包校验")

    # 恢复前快照：当前 <data>/ 先备一份（此时必须允许在「未运行」状态下打）
    if progress:
        progress("恢复前快照", 0, 0)
    snapshot = create_backup(notes="restore 前自动快照", force=True, data_dir=root)

    if progress:
        progress("解包", 0, 0)
    staging = root.with_name(root.name + ".restore-staging")
    if staging.exists():
        shutil.rmtree(staging)
    extract_archive(package, staging, compression=compression_of(package))

    if progress:
        progress("替换数据目录", 0, 0)
    _replace_tree(staging, root)

    if not manifest.full:
        warnings.append("可重建内容已排除（pg / bin / models），首次启动会自动重新获取")

    if progress:
        progress("自检", 0, 0)
    try:
        _post_restore_check(root)
    except BackupError as exc:
        logger.error(f"恢复后自检失败，回滚到恢复前快照：{exc}")
        _rollback(root, snapshot.path)
        raise BackupError(f"恢复后自检失败，已回滚到恢复前快照：{exc}") from exc

    return RestoreResult(
        restored_from=package,
        pre_restore_snapshot=snapshot.path,
        duration_s=time.monotonic() - start_time,
        warnings=tuple(warnings),
    )


def _app_running(root: Path) -> bool:
    """按 `instance.lock` 判应用是否在跑（能拿到排他锁 = 没在跑）。"""
    lock = root / "state" / "instance.lock"
    if not lock.is_file():
        return False
    try:
        import fcntl

        with lock.open("r+b") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(handle, fcntl.LOCK_UN)
        return False
    except OSError:
        return True


def _replace_tree(staging: Path, root: Path) -> None:
    """用 `staging` 的内容替换 `root`（保留 `root` 本身与其中的备份目录）。"""
    backup_dir = backups_dir(root)
    keep: Path | None = None
    if backup_dir.is_dir() and backup_dir.resolve().is_relative_to(root.resolve()):
        keep = root.with_name(root.name + ".backups-keep")
        if keep.exists():
            shutil.rmtree(keep)
        shutil.move(str(backup_dir), str(keep))

    old = root.with_name(root.name + ".old-tmp")
    if old.exists():
        shutil.rmtree(old)
    root.rename(old)
    staging.rename(root)
    shutil.rmtree(old, ignore_errors=True)

    if keep is not None:
        target = root / "backups"
        target.mkdir(parents=True, exist_ok=True)
        for item in keep.iterdir():
            shutil.move(str(item), str(target / item.name))
        shutil.rmtree(keep, ignore_errors=True)


def _rollback(root: Path, snapshot: Path) -> None:
    """自检失败时用恢复前快照覆盖回去。"""
    staging = root.with_name(root.name + ".rollback-staging")
    if staging.exists():
        shutil.rmtree(staging)
    extract_archive(snapshot, staging, compression=compression_of(snapshot))
    _replace_tree(staging, root)


def _post_restore_check(root: Path) -> None:
    """恢复后自检：关键目录、TOML 可解析、active 指向存在的 cfid。"""
    import tomllib

    missing = paths.missing_carried(root)
    # 只有 config/ 是恢复后必须有的；pgdata / knowledge 首次运行可不建，
    # skills / autorun 启动时由 ensure_dirs 幂等补齐（都只提示不阻断）
    blocking = [name for name in missing if name == "config"]
    if blocking:
        raise BackupError("恢复后缺少关键目录：config")

    config_dir = root / "config"
    for toml_file in config_dir.glob("*.toml"):
        try:
            tomllib.loads(toml_file.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise BackupError(f"恢复后配置无法解析（{toml_file.name}）：{exc}") from exc

    active = config_dir / "active"
    if active.is_file():
        cfid = active.read_text(encoding="utf-8").strip()
        if cfid and not (config_dir / cfid).is_dir():
            raise BackupError(f"active 指向的配置档不存在：{cfid}")


# ---------------------------------------------------------------------------
# 删除 / 校验
# ---------------------------------------------------------------------------


def delete_backup(package: Path) -> None:
    """删除一个备份包与它的校验旁车 / manifest 缓存。"""
    if not package.is_file():
        raise BackupError(f"备份包不存在：{package}")
    package.unlink()
    package.with_name(package.name + ".sha256").unlink(missing_ok=True)
    package.with_name(package.name + ".manifest.json").unlink(missing_ok=True)


def verify_backup(package: Path) -> list[str]:
    """校验一个备份包，返回警告列表（失败抛 `BackupError`）。"""
    manifest = read_package_manifest(package)
    errors, warnings = check_versions(manifest, current_schema=_schema_version())
    if errors:
        raise BackupError("；".join(errors))
    if not manifest.full:
        warnings.append("可重建内容已排除（首次启动会自动重新获取）")
    checksum = _read_checksum(package)
    if checksum:
        actual = hashlib.sha256(package.read_bytes()).hexdigest()
        if actual != checksum:
            raise BackupError("sha256 校验不一致")
    else:
        warnings.append("缺少 .sha256 旁车，未做完整包校验")
    return warnings


__all__ = [
    "backups_dir",
    "create_backup",
    "delete_backup",
    "list_backups",
    "read_package_manifest",
    "restore_backup",
    "verify_backup",
]
