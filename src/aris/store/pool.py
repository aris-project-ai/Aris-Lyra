"""数据库连接池（S5a）。

契约见 `docs/process/v1.0.0-plan.md` §3.7「连接失效与降级」。

- 池固定 **5 秒**借出超时（psycopg 默认 30 秒太长，PG 挂掉时调用方会干等）；
- 开 **checkout 检查**（借出前发一次空查询），PG 重启后死连接会被换掉；
- pgvector 适配器在池的 `configure` 回调里统一注册一次；
- 失败统一成 :class:`StoreUnavailable`，**不暴露 DSN / 路径**。

池是进程级单例：`store.connect` 借还、`store.ready` 探活、备份前「关池 → 停库」都用它。
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from loguru import logger

from .conf import get_store_config
from .pgenv import PgEnv, detect

# 借出超时默认值（秒）：实际取 store.toml 的 pool_timeout；PG 挂掉时调用方最多等这么久
POOL_TIMEOUT = 5.0
# store.ready 的探活超时（秒）
READY_TIMEOUT = 2.0


class StoreUnavailable(RuntimeError):
    """数据库不可用（没在跑 / 断线 / 池超时）。

    固定文案，不含 DSN 与路径；原始异常只进日志。
    """

    def __init__(self, detail: str = "") -> None:
        message = "数据库不可用：数据库没在跑？执行 `aris db start`"
        if detail:
            message += f"（{detail}）"
        super().__init__(message)


_lock = threading.RLock()  # get_pool() 持锁时会调 close_pool()，必须可重入
_pool: Any = None
_pool_dsn: str | None = None  # 当前池对应的 DSN：数据目录 / 端口变了就重建


def _configure(conn: Any) -> None:
    """池的 configure 回调：注册 pgvector 适配器（每连接一次）。"""
    try:
        from .vector import register_adapters

        register_adapters(conn)
    except Exception as exc:  # noqa: BLE001 —— 扩展没建时也要能用普通 SQL
        logger.debug(f"pgvector 适配器注册失败（不影响普通 SQL）：{exc}")


def _create(env: PgEnv) -> Any:
    """按配置建池（不阻塞连接；第一次借出时才真正连）。"""
    try:
        from psycopg_pool import ConnectionPool
    except ImportError as exc:  # pragma: no cover —— 依赖缺失属环境问题
        raise StoreUnavailable("缺少 psycopg_pool 依赖，请先运行 uv sync") from exc

    cfg = get_store_config()
    return ConnectionPool(
        conninfo=env.dsn,
        min_size=cfg.pool_min,
        max_size=cfg.pool_max,
        timeout=cfg.pool_timeout,
        check=ConnectionPool.check_connection,
        configure=_configure,
        open=True,
        name="aris-store",
    )


def get_pool(env: PgEnv | None = None, *, rebuild: bool = False) -> Any:
    """取进程级连接池（首次调用时建；`rebuild=True` 丢弃旧的重新建）。"""
    global _pool, _pool_dsn
    env = env or detect()
    with _lock:
        if _pool is not None and not rebuild and _pool_dsn == env.dsn:
            return _pool
        if _pool is not None:
            close_pool()
        _pool = _create(env)
        _pool_dsn = env.dsn
        return _pool


def close_pool() -> None:
    """关池（幂等）。备份流程「关池 → 停库」用；关完下次 `get_pool` 会重建。"""
    global _pool, _pool_dsn
    with _lock:
        pool, _pool, _pool_dsn = _pool, None, None
    if pool is None:
        return
    try:
        # 显式给个超时：进程退出时析构线程还在等连接会报 PythonFinalizationError
        pool.close(timeout=2.0)
    except Exception as exc:  # noqa: BLE001 —— 关池失败不该拖垮调用方
        logger.warning(f"关闭连接池失败：{exc}")


@contextmanager
def connection(*, timeout: float | None = None) -> Iterator[Any]:
    """从池借一个连接（`with` 退出即归还）。

    失败一律抛 :class:`StoreUnavailable`；**不要**对借出的连接调 `close()`
    （那会真的关掉池里的连接）。事务边界仍归调用方。
    """
    try:
        import psycopg
        from psycopg_pool import PoolClosed, PoolTimeout
    except ImportError as exc:  # pragma: no cover
        raise StoreUnavailable("缺少数据库依赖，请先运行 uv sync") from exc

    pool = get_pool()
    try:
        with pool.connection(timeout=timeout or get_store_config().pool_timeout) as conn:
            yield conn
    except (PoolTimeout, PoolClosed, psycopg.OperationalError) as exc:
        # 原始异常只进日志，不冒给业务层（不带 DSN / 路径）
        logger.warning(f"数据库连接失败：{type(exc).__name__}: {exc}")
        raise StoreUnavailable() from exc


def ready() -> bool:
    """`store.ready`：2 秒内探活，**只回 bool、不抛异常**。"""
    try:
        with connection(timeout=READY_TIMEOUT) as conn, conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return True
    except StoreUnavailable:
        return False
    except Exception as exc:  # noqa: BLE001 —— 探活绝不抛到调用方
        logger.debug(f"store.ready 探活异常：{exc}")
        return False


__all__ = [
    "POOL_TIMEOUT",
    "READY_TIMEOUT",
    "StoreUnavailable",
    "close_pool",
    "connection",
    "get_pool",
    "ready",
]
