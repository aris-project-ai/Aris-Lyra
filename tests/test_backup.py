"""S3：备份与恢复（打包 / manifest / 恢复 / 版本判定 / CLI）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from aris.backup import service
from aris.backup.archive import compression_of, create_archive, extract_archive
from aris.backup.manifest import check_versions, read_manifest
from aris.backup.models import (
    FORMAT_VERSION,
    BackupError,
    Manifest,
)
from aris.store.migrate import DB_SCHEMA_VERSION


@pytest.fixture(autouse=True)
def _no_running_db(monkeypatch: pytest.MonkeyPatch) -> None:
    """备份用例默认假设数据库未运行。

    真实机器上 PG 可能正跑着（备份会拒绝），用例不能依赖环境状态；
    需要「库在跑」的用例自己 monkeypatch 覆盖。
    """
    monkeypatch.setattr(service, "_database_running", lambda: False)


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """一个最小的 <data>/：config + characters + 一个可重建目录。"""
    root = tmp_path / "data"
    (root / "config").mkdir(parents=True)
    (root / "config" / "settings.toml").write_text('log_level = "INFO"\n', encoding="utf-8")
    (root / "characters").mkdir()
    (root / "characters" / "a.txt").write_text("hello", encoding="utf-8")
    (root / "models").mkdir()
    (root / "models" / "big.bin").write_text("should be excluded", encoding="utf-8")
    return root


# ---------- 归档 ----------


def test_create_and_extract_roundtrip(data_dir: Path, tmp_path: Path) -> None:
    package = tmp_path / "out.tar.zst"
    count, total, digest = create_archive(
        data_dir, package, compression="zstd", excluded=("backups", "models")
    )
    assert package.is_file()
    assert count >= 2
    assert total > 0

    dest = tmp_path / "restored"
    extract_archive(package, dest, compression="zstd", verify_sha256=digest)
    assert (dest / "characters" / "a.txt").read_text() == "hello"
    assert not (dest / "models").exists()


def test_extract_rejects_bad_checksum(data_dir: Path, tmp_path: Path) -> None:
    package = tmp_path / "out.tar.zst"
    create_archive(data_dir, package, compression="zstd", excluded=())
    with pytest.raises(BackupError):
        extract_archive(package, tmp_path / "x", compression="zstd", verify_sha256="0" * 64)


def test_compression_detected_from_name() -> None:
    assert compression_of(Path("a.tar.zst")) == "zstd"
    assert compression_of(Path("a.tar.gz")) == "gz"
    with pytest.raises(BackupError):
        compression_of(Path("a.zip"))


# ---------- 备份 ----------


def test_create_backup_writes_manifest_and_checksum(data_dir: Path) -> None:
    result = service.create_backup(notes="单元测试", data_dir=data_dir)
    assert result.path.is_file()
    assert result.path.with_name(result.path.name + ".sha256").is_file()
    assert result.excluded == service.REBUILDABLE_PATHS

    manifest = service.read_package_manifest(result.path)
    assert manifest.format_version == FORMAT_VERSION
    # schema 版本必须真写进去：曾经因为导入了不存在的名字而被静默吞成 None，
    # 「备份比当前程序新就拒绝恢复」的保护因此从未生效过
    assert manifest.db_schema_version == DB_SCHEMA_VERSION
    assert manifest.cfid == "normalconfig"
    assert manifest.full is False
    assert manifest.notes == "单元测试"
    assert manifest.contains_secrets is True
    assert manifest.payload_sha256


def test_full_backup_includes_rebuildable(data_dir: Path) -> None:
    result = service.create_backup(full=True, data_dir=data_dir)
    assert result.excluded == ()
    manifest = service.read_package_manifest(result.path)
    assert manifest.full is True
    assert "models" in manifest.excluded or manifest.excluded == ()


def test_list_backups_newest_first(data_dir: Path) -> None:
    first = service.create_backup(notes="a", data_dir=data_dir)
    second = service.create_backup(notes="b", data_dir=data_dir)
    infos = service.list_backups(data_dir)
    assert len(infos) >= 2
    assert {first.path.name, second.path.name} <= {info.name for info in infos}


def test_backup_names_do_not_collide_in_same_second(data_dir: Path) -> None:
    """同一秒打两份不能互相覆盖（恢复前快照踩过这个坑）。"""
    first = service.create_backup(notes="a", data_dir=data_dir)
    second = service.create_backup(notes="b", data_dir=data_dir)
    assert first.path != second.path
    assert first.path.is_file() and second.path.is_file()


def test_backup_refuses_when_db_running(data_dir: Path, monkeypatch) -> None:
    monkeypatch.setattr(service, "_database_running", lambda: True)
    with pytest.raises(BackupError, match="数据库正在运行"):
        service.create_backup(data_dir=data_dir)


def test_force_allows_backup_while_db_running(data_dir: Path, monkeypatch) -> None:
    monkeypatch.setattr(service, "_database_running", lambda: True)
    result = service.create_backup(force=True, data_dir=data_dir)
    assert result.path.is_file()


# ---------- 恢复 ----------


def test_restore_overwrites_and_keeps_backups(data_dir: Path) -> None:
    backup = service.create_backup(notes="origin", data_dir=data_dir)
    (data_dir / "characters" / "a.txt").write_text("BROKEN")

    result = service.restore_backup(backup.path, data_dir=data_dir)

    assert (data_dir / "characters" / "a.txt").read_text() == "hello"
    assert result.pre_restore_snapshot is not None
    assert result.pre_restore_snapshot.is_file()
    assert (data_dir / "backups").is_dir()
    assert not (data_dir.parent / (data_dir.name + ".restore-staging")).exists()


def test_restore_refuses_when_db_running(data_dir: Path, monkeypatch) -> None:
    backup = service.create_backup(data_dir=data_dir)
    monkeypatch.setattr(service, "_database_running", lambda: True)
    with pytest.raises(BackupError, match="数据库正在运行"):
        service.restore_backup(backup.path, data_dir=data_dir)


def test_restore_rolls_back_on_bad_config(data_dir: Path, tmp_path: Path) -> None:
    """恢复后的数据配置坏掉 → 自检失败 → 回滚到恢复前快照。"""
    backup = service.create_backup(data_dir=data_dir)

    # 篡改包里的配置，让恢复后自检失败
    tampered = tmp_path / "tampered.tar.zst"
    staging = tmp_path / "tamper-src"
    extract_archive(backup.path, staging, compression=compression_of(backup.path))
    (staging / "config" / "settings.toml").write_text("this is not toml =====", encoding="utf-8")
    create_archive(staging, tampered, compression="zstd", excluded=())

    with pytest.raises(BackupError, match="自检失败"):
        service.restore_backup(tampered, data_dir=data_dir)
    # 回滚后原内容还在
    assert (data_dir / "characters" / "a.txt").read_text() == "hello"


# ---------- manifest / 版本判定 ----------


def _manifest(**overrides) -> Manifest:
    base = {
        "format_version": FORMAT_VERSION,
        "created_at": "2026-11-29T00:00:00+00:00",
        "app_version": "0.4.7",
        "db_schema_version": 3,
        "platform": "linux",
        "arch": "x86_64",
        "cfid": "normalconfig",
        "full": False,
        "excluded": ("pg", "bin", "models"),
        "compression": "zstd",
        "file_count": 1,
        "total_bytes": 10,
        "notes": "",
        "contains_secrets": True,
        "payload_sha256": "a" * 64,
    }
    base.update(overrides)
    return Manifest(**base)


def test_check_versions_rejects_newer_format() -> None:
    errors, _ = check_versions(_manifest(format_version=FORMAT_VERSION + 1))
    assert errors


def test_check_versions_rejects_newer_schema() -> None:
    errors, _ = check_versions(_manifest(db_schema_version=99), current_schema=3)
    assert errors


def test_check_versions_allows_old_schema_with_warning() -> None:
    errors, warnings = check_versions(_manifest(db_schema_version=None), current_schema=3)
    assert not errors
    assert warnings


def test_check_versions_rejects_schema_newer_than_the_running_program() -> None:
    """走真实取值（不再手传 current_schema）：比当前程序新就必须拒绝恢复。"""
    errors, _ = check_versions(
        _manifest(db_schema_version=DB_SCHEMA_VERSION + 1), current_schema=DB_SCHEMA_VERSION
    )
    assert any("高于当前程序" in item for item in errors)


def _schema_known_by_every_owner() -> int:
    """把所有 owner 的迁移都登记上，算出程序认识的 schema 规模。

    全局登记表（`store.migrate`）里的条目数，加上各自独立迁移链的最新版本号
    （memory 逐库迁移不在全局登记表里）。按文件发现 owner，新增模块不用改这里。
    """
    import importlib

    import aris
    from aris.store.migrate import all_migrations

    total = 0
    for path in sorted((Path(aris.__file__).parent).glob("*/migrations.py")):
        module = importlib.import_module(f"aris.{path.parent.name}.migrations")
        register = getattr(module, "register_migrations", None)
        if callable(register):
            register()
        total += int(getattr(module, "LATEST_VERSION", 0))
    return len(all_migrations()) + total


def test_db_schema_version_tracks_every_owner() -> None:
    """`DB_SCHEMA_VERSION` 必须跟得上全部 owner 的迁移（它是手写常量，原因见 store.migrate）。

    漏改的后果不是报错，而是保护悄悄失效：新程序做的备份，旧程序也敢恢复。
    """
    expected = _schema_known_by_every_owner()
    assert expected == DB_SCHEMA_VERSION, (
        f"迁移登记有变化：请把 store.migrate.DB_SCHEMA_VERSION 改成 {expected}"
    )


def test_manifest_missing_field_rejected(data_dir: Path) -> None:
    with pytest.raises(BackupError, match="缺少字段"):
        Manifest.from_dict({"format_version": 1})


def test_manifest_roundtrip(data_dir: Path) -> None:
    result = service.create_backup(data_dir=data_dir)
    staged = data_dir.parent / "m"
    extract_archive(result.path, staged, compression=compression_of(result.path))
    manifest = read_manifest(staged)
    assert manifest.to_dict()["cfid"] == "normalconfig"


# ---------- 删除 / 校验 ----------


def test_delete_removes_package_and_checksum(data_dir: Path) -> None:
    result = service.create_backup(data_dir=data_dir)
    service.delete_backup(result.path)
    assert not result.path.exists()
    assert not result.path.with_name(result.path.name + ".sha256").exists()


def test_verify_reports_warnings(data_dir: Path) -> None:
    result = service.create_backup(data_dir=data_dir)
    warnings = service.verify_backup(result.path)
    assert any("可重建内容" in item for item in warnings)
