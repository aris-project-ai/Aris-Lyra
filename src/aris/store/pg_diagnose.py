"""S11.1 PostgreSQL 来源诊断与便携版安装（单飞、后台、不删数据目录）。"""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

from ..infra.components import PGVECTOR, POSTGRESQL
from .bootstrap import bootstrap_env, ensure_database, is_running, start
from .pgenv import PgEnv, PgSource, detect, ownership_error
from .startup import StartupState, gate

if TYPE_CHECKING:
    from ..service.types import JsonObject

_VERSION_RE = re.compile(r"(\d+)(?:\.(\d+))?")

HINT_UNSATISFIED = (
    "当前 PostgreSQL 不满足要求：请安装 / 升级系统 PostgreSQL {pg} 与 pgvector {vec}，"
    "或在 WebUI 点击「安装便携版」。系统未安装时也可直接点「安装便携版」。"
)


def _major(text: str) -> str:
    """从 ``postgresql (PostgreSQL) 19.0`` 或 ``19`` 取主版本号。"""
    match = _VERSION_RE.search(text)
    return match.group(1) if match else ""


def _system_pg_major(env: PgEnv) -> str:
    """执行 ``postgres --version`` 取系统二进制主版本（不启动服务）。"""
    if env.bin_dir is None:
        return ""
    try:
        out = subprocess.run(
            [str(env.bin_dir / "postgres"), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug(f"系统 postgres --version 失败：{exc}")
        return ""
    return _major(out.stdout or out.stderr)


def _system_vector_version() -> str:
    """从 ``pg_config --sharedir`` 读系统 vector.control 的 default_version。"""
    pg_config = shutil.which("pg_config")
    if pg_config is None:
        return ""
    try:
        out = subprocess.run(
            [pg_config, "--sharedir"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        control = Path(out.stdout.strip()) / "extension" / "vector.control"
        if not control.is_file():
            return ""
        for line in control.read_text(encoding="utf-8").splitlines():
            if line.startswith("default_version"):
                return line.split("=", 1)[1].strip().strip("'\"")
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug(f"系统 pgvector 探测失败：{exc}")
    return ""


@dataclass
class InstallState:
    """便携版后台安装状态（单一真相源，供诊断与 WebUI 轮询）。"""

    running: bool = False
    detail: str = ""
    error: str = ""


class PortableInstaller:
    """后台单飞安装便携 PG（只写 <data>/pg 与 store.toml，绝不动 pgdata）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = InstallState()
        self._thread: threading.Thread | None = None

    @property
    def state(self) -> InstallState:
        with self._lock:
            return InstallState(self._state.running, self._state.detail, self._state.error)

    def start(self) -> bool:
        """返回是否新触发；已在安装中或就绪时返回 False。"""
        with self._lock:
            if self._state.running:
                return False
            self._state = InstallState(running=True, detail="正在获取便携 PostgreSQL…")
            thread = threading.Thread(target=self._run, name="aris-pg-install", daemon=True)
            self._thread = thread
        thread.start()
        return True

    def _run(self) -> None:
        try:
            self._select_project_source()
            env = detect()
            if env.source is not PgSource.PROJECT:
                env = PgEnv(
                    source=PgSource.PROJECT,
                    prefix=env.prefix,
                    bin_dir=(
                        env.prefix / "bin" if (env.prefix / "bin" / "postgres").is_file() else None
                    ),
                    pgdata=env.pgdata,
                    run_dir=env.run_dir,
                    log_file=env.log_file,
                    port=env.port,
                    user=env.user,
                    dbname=env.dbname,
                )
            bootstrap_env(env)
            env = detect()
            if not is_running(env):
                start(env)
            ensure_database(env)
            gate.mark_ready()
        except Exception as exc:  # noqa: BLE001 —— 失败落状态供重试与回执
            logger.error(f"安装便携 PostgreSQL 失败：{exc}")
            with self._lock:
                self._state = InstallState(running=False, error=str(exc))
        else:
            with self._lock:
                self._state = InstallState(running=False, detail="便携 PostgreSQL 已就绪")

    @staticmethod
    def _select_project_source() -> None:
        """把 store.toml [pg].source 固定为 project，确保后续启动也用便携版。"""
        import tomllib

        import tomlkit

        from ..infra.toml import config_path

        path = config_path("store.toml")
        if path is None:
            return
        try:
            doc = tomlkit.parse(path.read_text(encoding="utf-8"))
        except OSError, tomllib.TOMLDecodeError:
            doc = tomlkit.document()
        table: Any = doc.get("pg")
        if not hasattr(table, "append"):
            table = tomlkit.table()
            doc["pg"] = table
        table["source"] = "project"
        path.write_text(tomlkit.dumps(doc), encoding="utf-8")


installer = PortableInstaller()


def pg_diagnose() -> JsonObject:
    """诊断当前 PG 是否满足要求；返回可直接展示给用户的状态与提示。"""
    from . import _ready

    st = installer.state
    install: JsonObject = {"running": st.running, "detail": st.detail, "error": st.error}
    base: JsonObject = {
        "ready": False,
        "deferred": False,
        "source": "",
        "reason": "",
        "hint": "",
        "install": install,
    }
    if gate.state != StartupState.READY:
        base["deferred"] = True
        base["reason"] = "按需启动中（首次使用时自动拉起）"
        return base
    try:
        if _ready():
            env = detect()
            base["ready"] = True
            base["source"] = env.source.value
            return base
        env = detect()
        base["source"] = env.source.value
        problems: list[str] = []
        if env.source in (PgSource.ENV, PgSource.SYSTEM):
            sys_major = _system_pg_major(env)
            want_pg = POSTGRESQL.version
            if sys_major != want_pg:
                problems.append(f"系统 PostgreSQL 主版本 {sys_major or '未找到'}，要求 {want_pg}")
            vec = _system_vector_version()
            if vec != PGVECTOR.version:
                problems.append(f"系统 pgvector 版本 {vec or '未安装'}，要求 {PGVECTOR.version}")
        elif env.source is PgSource.MISSING:
            problems.append("未检测到系统 PostgreSQL，也未安装便携版")
        if (env.pgdata / "PG_VERSION").is_file():
            data_major = (env.pgdata / "PG_VERSION").read_text(encoding="utf-8").strip()
            sys_major = _system_pg_major(env)
            if sys_major and data_major != sys_major:
                problems.append(f"已有数据目录 PG {data_major} 与系统 PG {sys_major} 主版本不符")
        owner = ownership_error(env.pgdata) if env.initialized else None
        if owner:
            problems.append(owner)
        base["reason"] = "；".join(problems) or "数据库未运行"
        base["hint"] = HINT_UNSATISFIED.format(pg=POSTGRESQL.version, vec=PGVECTOR.version)
    except Exception as exc:  # noqa: BLE001 —— 诊断绝不抛给页面
        base["reason"] = str(exc)
        base["hint"] = HINT_UNSATISFIED.format(pg=POSTGRESQL.version, vec=PGVECTOR.version)
    return base


def install_portable() -> JsonObject:
    """后台单飞安装便携版（只写 <data>/pg，不动 <data>/pgdata）。"""
    started = installer.start()
    return {
        "started": started,
        "detail": installer.state.detail or installer.state.error,
    }


__all__ = ["HINT_UNSATISFIED", "install_portable", "installer", "pg_diagnose"]
