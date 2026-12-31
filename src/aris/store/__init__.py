"""store 模块 —— 存储与向量基础设施（PostgreSQL + embedding）。

定位（2026-09-18 定案，见 docs/forAiDoc/KNOWLEDGE-BASE.md 第 4.1 节）：

- embedding 抽象与 PostgreSQL/pgvector 基础设施（DSN、连接、迁移、向量检索 helper）
  都收在本模块，供 `knowledge/` / `memory/` 复用，避免两套连接与迁移；
- **不认识**业务模块，不做业务语义——依赖方向恒为「业务 →（总线）→ store」。

总线服务：
- ``store.health`` —— 数据库探活（服务端版本 / vector 扩展版本 / 当前库）
- ``store.embed`` —— 文本 → 向量（门面：转调 ``inference.embed``，本模块不算向量）
- ``store.migrate.run`` / ``store.migrate.pending`` —— 迁移执行与待办查询
- ``store.vector.search`` / ``upsert`` / ``ensure_index`` / ``dimension`` ——
  pgvector 通用动作（业务语义留在 `knowledge/` / `memory/`）
- ``store.start`` / ``store.stop`` —— 启动编排用（确保可用并迁移；只停自己拉起的实例）
- ``store.embed_preload`` / ``store.embed_status`` —— 后台预热与就绪状态

实现进度：环境探测、便携实例获取、连接与探活、迁移机制与向量检索 helper 均已就位；
向量计算归 ``inference`` 的独立 worker（本地 provider 已退役）。
"""

from __future__ import annotations

from typing import Any

from loguru import logger

from aris.service.inference.embed import dimension as bus_inference_embed_dimension
from aris.service.inference.embed import preload as bus_inference_embed_preload
from aris.service.inference.embed import run as bus_inference_embed_run
from aris.service.inference.embed import status as bus_inference_embed_status
from aris.service.store import connect as bus_store_connect
from aris.service.store import db_status as bus_store_db_status
from aris.service.store import ensure_started as bus_store_ensure_started
from aris.service.store import health as bus_store_health
from aris.service.store import install_portable as bus_store_install_portable
from aris.service.store import likely_running as bus_store_likely_running
from aris.service.store import pg_diagnose as bus_store_pg_diagnose
from aris.service.store import pool_close as bus_store_pool_close
from aris.service.store import ready as bus_store_ready
from aris.service.store import start as bus_store_start
from aris.service.store import startup_state as bus_store_startup_state
from aris.service.store import stop as bus_store_stop
from aris.service.store.embed import dimension as bus_store_embed_dimension
from aris.service.store.embed import preload as bus_store_embed_preload
from aris.service.store.embed import run as bus_store_embed_run
from aris.service.store.embed import status as bus_store_embed_status
from aris.service.store.migrate import pending as bus_store_migrate_pending
from aris.service.store.migrate import run as bus_store_migrate_run
from aris.service.store.vector import count as bus_store_vector_count
from aris.service.store.vector import dimension as bus_store_vector_dimension
from aris.service.store.vector import ensure_index as bus_store_vector_ensure_index
from aris.service.store.vector import search as bus_store_vector_search
from aris.service.store.vector import upsert as bus_store_vector_upsert

from ..infra.components import PGVECTOR
from .bootstrap import (
    BootstrapError,
    align_user,
    bootstrap_env,
    choose_port,
    ensure_database,
    is_running,
    pgvector_outdated,
    probe_relocatable,
    probe_runnable,
    start,
    stop,
    upgrade_pgvector,
)
from .conf import StoreConfig, get_store_config
from .embedding import EmbeddingError, EmbeddingProvider, get_provider
from .pgenv import PgEnv, PgSource, detect, ownership_error
from .startup import StartupState, gate


def _embed_dimension() -> int:
    """总线服务：当前 embedding 的向量维度（建表前要先问它）。

    S5b 起向量计算归 `inference`，这里只做门面：`inference.embed.dimension`
    不加载模型就能给维度。inference 关闭时 `get_provider()` 会抛出可操作的错误——
    本地 provider 已退役，维度是模型的身份，拿不到就报错，不猜。
    """
    dimension = bus_inference_embed_dimension()
    if dimension:
        return int(dimension)
    return get_provider().dimension


def _connect() -> Any:
    """总线服务：从连接池借一个连接（`with call("store.connect") as conn:`）。

    边界：**「怎么连」由 store 决定**（池 / DSN / 适配器），但业务模块自己的
    建表与业务 SQL 归各模块所有——它们经此服务取连接后自行执行，不再各自
    处理 DSN 与凭据。**对借出的连接不要调 close()**（会真的关掉池里的连接）。
    """
    from .pool import StoreUnavailable, connection

    if gate.state != StartupState.READY:
        raise StoreUnavailable("PostgreSQL 尚未就绪（lazy 启动中）")
    return connection()


def _health() -> dict[str, Any]:
    """总线服务：数据库探活。"""
    from .db import health

    return health(detect())


def _embed(texts: list[str]) -> list[list[float]]:
    """总线服务：文本 → 向量（门面，S5b 起转调 `inference.embed`）。

    为什么保留这个服务名：`knowledge` / `memory` 的调用点不必改动，
    `store` 仍是「取向量」的唯一入口；实现搬到 `inference` 的 worker 里。
    inference 关闭时给出可读错误（而不是 ServiceMissing），因为调用方
    期望的是「向量不可用」，不是「装配 bug」。
    """

    if not bus_inference_embed_run.bound:
        raise EmbeddingError(
            "本地推理模块未启用：知识库与记忆需要它来算向量"
            "（在 modules.toml 里把 inference 设为 true 后重启）"
        )
    # S10.6 lazy：未预热时首次取向量触发后台单飞预热
    if bus_store_embed_preload.bound:
        status = bus_store_embed_status() if bus_store_embed_status.bound else {}
        if str((status or {}).get("status", "")) in ("", "idle", "skipped"):
            bus_store_embed_preload()
    return bus_inference_embed_run(texts)


def _migrate_run() -> list[str]:
    """总线服务：应用全部待执行迁移，返回本次应用的 id。"""
    from .migrate import run
    from .pool import connection

    with connection() as conn:
        return run(conn)


def _migrate_pending() -> list[str]:
    """总线服务：列出待执行迁移 id。"""
    from .migrate import pending_ids
    from .pool import connection

    with connection() as conn:
        return pending_ids(conn)


def _vector_search(table: str, query: list[float], **options: Any) -> list[dict[str, Any]]:
    """总线服务：向量近邻检索（参数见 store.vector.search）。"""
    from .pool import connection
    from .vector import search

    with connection() as conn:
        return search(conn, table, query, **options)


def _vector_upsert(table: str, rows: list[dict[str, Any]], **options: Any) -> int:
    """总线服务：按主键 upsert（序列字段按 vector 处理），返回影响行数。"""
    from .pool import connection
    from .vector import upsert

    with connection() as conn:
        affected = upsert(conn, table, rows, **options)
        conn.commit()
        return affected


def _vector_ensure_index(table: str, column: str = "embedding", **options: Any) -> str:
    """总线服务：建 HNSW 索引（幂等），返回索引名。"""
    from .pool import connection
    from .vector import ensure_index

    with connection() as conn:
        name = ensure_index(conn, table, column, **options)
        conn.commit()
        return name


def _vector_dimension(table: str, column: str = "embedding") -> int | None:
    """总线服务：读某表向量列维度（换维度 = 重建表 + 重摄入，见 C1 定案）。"""
    from .pool import connection
    from .vector import table_dimension

    with connection() as conn:
        return table_dimension(conn, table, column)


def _vector_count(table: str, **options: Any) -> int:
    """总线服务：统计行数（options 见 store.vector.count，如 where/params）。"""
    from .pool import connection
    from .vector import count

    with connection() as conn:
        return count(conn, table, **options)


# 启动编排（serve）用状态：实例是否由本次 serve 自启（退出时只停自己拉起的），
# embedding 预热进度（idle / warming / ready / failed / skipped）
_db_started_by_serve = False
_embed_state: dict[str, Any] = {"status": "idle", "detail": "未预热"}


def _db_status() -> dict[str, Any]:
    """总线服务：数据库实例状态（只读，不启动任何东西）。

    供 `aris serve` 的探针与将来的状态面板区分三种情形：未初始化 / 未运行 / 在跑；
    并附带可迁移性体检项（二进制能否运行、角色名、数据目录属主）。
    """
    env = detect()
    installed = bool(env.installed and (env.pgdata / "PG_VERSION").exists())
    running = is_running(env) if installed else False
    runnable, runnable_detail = probe_runnable(env) if env.installed else (False, "未安装")
    pending: list[str] = []
    if running:
        pending = _migrate_pending()
    return {
        "installed": installed,
        "running": running,
        "port": env.port,
        "user": env.user,
        "source": str(env.source),
        "runnable": runnable,
        "runnable_detail": runnable_detail,
        "ownership_error": ownership_error(env.pgdata) if installed else None,
        "started_by_serve": _db_started_by_serve,
        "pending_migrations": pending,
    }


def _start(*, autostart: bool = True, init_if_missing: bool = True) -> dict[str, Any]:
    """总线服务：确保数据库可用（缺则自建、没跑则自启）并应用迁移（serve 启动步骤）。

    ``init_if_missing`` 是「clone 下来一条命令起服务」的关键：便携实例不存在时
    自动获取（micromamba + conda-forge，需联网，首次约数分钟）。

    可迁移性（D14）都在这条路径上落地，顺序不可颠倒：

    1. **二进制实际可运行**验证 → ``<data>/pg`` 跑不起来就重新获取（``pgdata`` 不动）
    2. **数据目录属主**检查 → 属主不是当前用户时报可操作错误（不自动 chown）
    3. **端口**被占 → 换一个可用端口（不落配置）
    4. **角色名**在线对齐（换机后角色名可能与宿主用户名不同）→ 写 ``pgdata/aris-role``

    pgvector 的版本钉变了（``infra/components.py``）时：实例停着就在起库前就地重新编译，
    起库后把库里的扩展版本跟上；实例在跑则不替换运行中的库文件，报可操作错误。
    """
    global _db_started_by_serve
    env = detect()

    # ① 文件在 ≠ 能跑：换平台/架构后 <data>/pg 里的二进制会在本机直接报格式错误
    if env.installed:
        ok, why = probe_runnable(env)
        if ok:
            # 二进制能跑还不够：确认当前环境的 zoneinfo 齐备（构建机绝对路径不代表失效）
            ok, why = probe_relocatable(env)
        if not ok:
            if env.source is PgSource.PROJECT:
                logger.warning(f"便携 PostgreSQL 在本机跑不起来（{why}），重新获取 ...")
                env = bootstrap_env(env, force=True)
                _db_started_by_serve = True  # bootstrap_env 已经把它拉起来了
            else:
                raise BootstrapError(f"PostgreSQL（{env.source}）无法运行：{why}")

    installed = bool(env.installed and env.initialized)

    # ② 属主变了就起不来，且不是我们该替用户决定的事（可能要 sudo）
    hint = ownership_error(env.pgdata) if installed else None
    if hint:
        raise BootstrapError(hint)

    if not installed:
        if not init_if_missing:
            raise BootstrapError("便携数据库尚未初始化：先执行 `aris db init`")
        logger.info("首次运行：正在获取便携 PostgreSQL + pgvector（需联网，首次约数分钟）...")
        env = bootstrap_env(env)
        _db_started_by_serve = True

    running = is_running(env)
    # pgvector 的版本钉变了（升级）：趁实例停着就地重新编译；在跑则不替换运行中的库文件
    outdated = pgvector_outdated(env)
    if outdated is not None and running:
        raise BootstrapError(
            f"pgvector 需要升级（已装 {outdated or '未装'}，当前要求 {PGVECTOR.version}）："
            "先执行 `aris db stop`，再次启动时会自动重新编译"
        )
    if not running:
        if not autostart:
            raise BootstrapError("数据库未运行，且已禁用自启：先执行 `aris db start`")
        if outdated is not None:
            upgrade_pgvector(env)
        env = choose_port(env)  # ③ 端口被占则换端口
        logger.info(f"数据库未运行，正在自启便携实例（端口 {env.port}）...")
        start(env)
        _db_started_by_serve = True

    env = align_user(env)  # ④ 角色名在线复核（写 pgdata/aris-role）
    ensure_database(env)  # 幂等：建库 + 建 vector 扩展 + 库内扩展版本跟上已装版本
    applied = _migrate_run()
    gate.mark_ready()
    return {
        "created": not installed,
        "running_before": running,
        "started_by_serve": _db_started_by_serve,
        "port": env.port,
        "user": env.user,
        "migrations": applied,
    }


def _stop(*, only_self_started: bool = True) -> bool:
    """总线服务：停止数据库；默认只停「本次 serve 自启的」，原本在跑的不动。"""
    global _db_started_by_serve
    if only_self_started and not _db_started_by_serve:
        return False
    stopped = stop(detect())
    _db_started_by_serve = False
    return stopped


def _startup_state() -> dict:
    """总线服务：lazy 启动状态（enabled / state / reason）。"""
    return dict(gate.as_dict())


def _ready() -> bool:
    """总线服务：store.ready —— 2 秒内探活，只回 bool，不抛异常。"""
    if gate.state != StartupState.READY:
        return False
    from .pool import ready

    return ready()


def _likely_running() -> bool:
    """总线服务：零成本粗判实例是否在跑（只探 socket，不建连接池）。

    页面在库没起来时要快速降级，不能等 5 秒的连接池超时；
    权威探活仍是 store.ready。
    """
    if gate.state != StartupState.READY:
        return False
    from .precheck import likely_running

    return likely_running()


def _pool_close() -> bool:
    """总线服务：关连接池（备份前「关池 → 停库」用；下次借出会自动重建）。"""
    from .pool import close_pool

    close_pool()
    return True


def _embed_preload() -> dict[str, Any]:
    """总线服务：后台预热 embedding（委托 inference；S5b 起它是真实现方）。"""

    if not bus_inference_embed_preload.bound:
        _embed_state.update(status="skipped", detail="inference 模块未启用")
        return dict(_embed_state)
    state = bus_inference_embed_preload() or {}
    _embed_state.update(
        status=str(state.get("status", "idle")),
        detail=str(state.get("detail", "")),
    )
    return dict(_embed_state)


def _embed_status() -> dict[str, Any]:
    """总线服务：embedding 预热状态（不触发加载）。

    inference 启用时读它的事实（真状态机在那里），否则退回本地状态。
    """

    if bus_inference_embed_status.bound:
        return dict(bus_inference_embed_status() or _embed_state)
    return dict(_embed_state)


def register() -> None:
    """注册 store 的总线服务（由组装根按模块开关显式调用）。

    可关模块的 `__init__.py` 只做定义 / re-export，不在此处 `provide()`：
    否则「关掉 store 只 import 一下」也会把服务注册进去（AGENTS §6）。
    """
    bus_store_health.bind(_health)
    bus_store_embed_run.bind(_embed)
    bus_store_embed_dimension.bind(_embed_dimension)
    bus_store_connect.bind(_connect)
    bus_store_migrate_run.bind(_migrate_run)
    bus_store_migrate_pending.bind(_migrate_pending)
    bus_store_vector_search.bind(_vector_search)
    bus_store_vector_upsert.bind(_vector_upsert)
    bus_store_vector_ensure_index.bind(_vector_ensure_index)
    bus_store_vector_dimension.bind(_vector_dimension)
    bus_store_vector_count.bind(_vector_count)
    bus_store_start.bind(_start)
    bus_store_startup_state.bind(_startup_state)
    from .pg_diagnose import install_portable as _install_portable
    from .pg_diagnose import pg_diagnose as _pg_diagnose

    bus_store_pg_diagnose.bind(_pg_diagnose)
    bus_store_install_portable.bind(_install_portable)
    bus_store_ensure_started.bind(gate.trigger)
    bus_store_db_status.bind(_db_status)
    bus_store_stop.bind(_stop)
    bus_store_ready.bind(_ready)
    bus_store_likely_running.bind(_likely_running)
    bus_store_pool_close.bind(_pool_close)
    bus_store_embed_preload.bind(_embed_preload)
    bus_store_embed_status.bind(_embed_status)


__all__ = [
    "BootstrapError",
    "EmbeddingError",
    "EmbeddingProvider",
    "PgEnv",
    "PgSource",
    "StoreConfig",
    "align_user",
    "bootstrap_env",
    "choose_port",
    "detect",
    "get_provider",
    "get_store_config",
    "is_running",
    "probe_runnable",
    "register",
    "start",
    "stop",
]
