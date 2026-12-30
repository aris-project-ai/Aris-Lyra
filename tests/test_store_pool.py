"""S5a：连接池失败语义 + 外部 PG 判定 + 便携实例可搬运性。"""

from __future__ import annotations

from pathlib import Path

import pytest

from aris.store import pool
from aris.store.external import DB_BACKUP_NONE, DbDumpResult, is_external, manifest_fields


class _FakeEnv:
    """最小 PgEnv 替身（只需 installed / bin_dir）。"""

    def __init__(self, bin_dir: Path) -> None:
        self.bin_dir = bin_dir

    @property
    def installed(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def _close_pool():
    """每个用例后关池，避免用例间串状态。"""
    yield
    pool.close_pool()


def test_ready_returns_false_when_db_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """store.ready 只回 bool，不抛异常（契约 §3.7）。"""
    monkeypatch.setattr(pool, "get_pool", lambda *a, **k: _BrokenPool())
    assert pool.ready() is False


class _BrokenPool:
    """模拟借不到连接的池。"""

    def connection(self, **kwargs):
        raise pool.StoreUnavailable()


def test_connection_raises_store_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """借不到连接抛 StoreUnavailable，且不带 DSN / 路径。

    用坏池模拟「库连不上」，不依赖本机 PG 是否在跑。
    """
    monkeypatch.setattr(pool, "get_pool", lambda *a, **k: _BrokenPool())
    with pytest.raises(pool.StoreUnavailable) as exc, pool.connection(timeout=0.2):
        pass
    message = str(exc.value)
    assert "postgresql://" not in message
    assert "55432" not in message
    assert "aris db start" in message


def test_store_unavailable_fixed_text() -> None:
    error = pool.StoreUnavailable("详情")
    assert "数据库不可用" in str(error)
    assert "详情" in str(error)


def test_close_pool_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    """关池幂等；重复关不抛。"""
    pool.close_pool()
    pool.close_pool()


def test_pool_timeout_constant() -> None:
    assert pool.POOL_TIMEOUT == 5.0
    assert pool.READY_TIMEOUT == 2.0


def test_create_pool_uses_configured_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """store.toml 的 pool_timeout 真正接到连接池，而非只存在于配置类。"""
    from types import SimpleNamespace

    import psycopg_pool

    from aris.store.conf import StoreConfig

    captured: dict = {}

    class _FakePool:
        check_connection = staticmethod(lambda conn: True)

        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(psycopg_pool, "ConnectionPool", _FakePool)
    monkeypatch.setattr(
        pool,
        "get_store_config",
        lambda: StoreConfig(pool_min=1, pool_max=2, pool_timeout=0.35),
    )
    pool.get_pool(SimpleNamespace(dsn="postgresql://aris@127.0.0.1:55432/aris"), rebuild=True)
    assert captured["timeout"] == 0.35


def test_connection_default_timeout_uses_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """connection() 未显式传 timeout 时按配置读，不使用硬编码常量。"""
    from aris.store.conf import StoreConfig

    class _RecordingPool:
        last_timeout: float | None = None

        def connection(self, *, timeout: float | None = None):
            _RecordingPool.last_timeout = timeout

            class _Ctx:
                def __enter__(self):
                    return object()

                def __exit__(self, *args):
                    return False

            return _Ctx()

    monkeypatch.setattr(pool, "get_store_config", lambda: StoreConfig(pool_timeout=0.35))
    monkeypatch.setattr(pool, "get_pool", lambda *a, **k: _RecordingPool())
    with pool.connection():
        pass
    assert _RecordingPool.last_timeout == 0.35


def test_is_external_default_false(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认（本地便携实例）不算外部。"""
    from aris.store.pgenv import PgSource

    class _Env:
        source = PgSource.PROJECT

        @property
        def dsn(self) -> str:
            return "postgresql://aris@127.0.0.1:55432/aris"

    assert is_external(_Env()) is False


def test_is_external_when_remote_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    from aris.store.pgenv import PgSource

    class _Env:
        source = PgSource.SYSTEM

        @property
        def dsn(self) -> str:
            return "postgresql://u@db.example.com:5432/aris"

    assert is_external(_Env()) is True


def test_manifest_fields_none() -> None:
    result = DbDumpResult(
        kind=DB_BACKUP_NONE, path=None, server_major="18", dump_major=None, detail="未备份"
    )
    fields = manifest_fields(result)
    assert fields["db_backup"] == DB_BACKUP_NONE
    assert fields["db_server_major"] == "18"


def test_probe_relocatable_detects_stale_prefix(tmp_path: Path) -> None:
    """二进制里烧着已失效的 zoneinfo 路径 → 判为不可搬运。"""
    from aris.store.bootstrap import probe_relocatable

    bin_dir = tmp_path / "pg" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "postgres"
    fake.write_bytes(b"\x00\x00/home/nowhere/old-prefix/share/zoneinfo\x00\x00")

    ok, why = probe_relocatable(_FakeEnv(bin_dir))
    assert ok is False
    assert "zoneinfo" in why


def test_probe_relocatable_ok_when_prefix_exists(tmp_path: Path) -> None:
    from aris.store.bootstrap import probe_relocatable

    prefix = tmp_path / "pg"
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True)
    (prefix / "share" / "zoneinfo").mkdir(parents=True)
    fake = bin_dir / "postgres"
    fake.write_bytes(b"\x00" + str(prefix / "share" / "zoneinfo").encode() + b"\x00")

    ok, why = probe_relocatable(_FakeEnv(bin_dir))
    assert ok is True, why


def test_probe_relocatable_allows_conda_build_prefix(tmp_path: Path) -> None:
    """conda-forge 烧入 /pg 构建前缀属正常，当前 prefix 齐备即可搬运。"""
    from aris.store.bootstrap import probe_relocatable

    prefix = tmp_path / "pg"
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True)
    (prefix / "share" / "zoneinfo").mkdir(parents=True)
    (bin_dir / "postgres").write_bytes(b"\x00\x00/pg/share/zoneinfo\x00\x00")

    ok, why = probe_relocatable(_FakeEnv(bin_dir))
    assert ok is True, why
