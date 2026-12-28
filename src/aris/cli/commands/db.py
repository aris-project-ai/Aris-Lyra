""" "db 命令域：便携 PG 管理（含 psql 透传）。"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from aris.i18n import t

if TYPE_CHECKING:
    from aris.store.pgenv import PgEnv


def _db_env_summary(env: PgEnv) -> str:
    """数据库环境一行摘要（来源 / 可执行 / 数据目录 / 端口 / 角色 / 库名）。"""
    bin_dir = str(env.bin_dir) if env.bin_dir else t("cli.db.bin_missing")
    return t(
        "cli.db.env_summary",
        source=env.source,
        bin=bin_dir,
        pgdata=env.pgdata,
        port=env.port,
        user=env.user,
        dbname=env.dbname,
    )


def _cmd_db(args: argparse.Namespace) -> int:
    """数据库环境管理：init / start / stop / status / psql。"""
    import subprocess

    from aris.store import BootstrapError, bootstrap_env, is_running, start, stop
    from aris.store.pgenv import detect

    env = detect()
    action = args.db_command

    if action == "init":
        from aris.store.bootstrap import probe_relocatable

        # <data>/ 搬过位置时，便携 PG 的编译期路径会失效：强制重新获取（S5a）
        force = False
        relocatable, reason = probe_relocatable(env)
        if not relocatable:
            print(t("cli.db.relocating", reason=reason))
            force = True
        try:
            env = bootstrap_env(env, force=force)
        except BootstrapError as e:
            print(t("cli.web.error", error=e))
            return 1
        print(_db_env_summary(env))
        return 0

    if action == "status":
        print(_db_env_summary(env))
        if not env.installed:
            print(t("cli.db.status.not_installed"))
            return 1
        running = is_running(env)
        print(t("cli.db.status.running") if running else t("cli.db.status.stopped"))
        if running and not args.no_probe:
            try:
                from aris.store.db import health

                info = health(env)
            except Exception as e:  # 探活失败只提示，不改 status 的退出码语义  # noqa: BLE001
                print(t("cli.db.connect_failed", error=e))
            else:
                vector = info["vector_version"] or t("cli.components.missing")
                print(t("cli.db.status.server", server=info["server_version"], vector=vector))
        return 0

    if not env.installed:
        print(t("cli.db.error.not_installed"))
        return 1

    if action == "start":
        from aris.store import align_user, choose_port
        from aris.store.bootstrap import ensure_database, pgvector_outdated, upgrade_pgvector

        # pgvector 的版本钉变了：趁实例没起来就地重新编译，起库后把库里的扩展版本也跟上
        upgraded = False
        if pgvector_outdated(env) is not None and not is_running(env):
            try:
                upgrade_pgvector(env)
            except BootstrapError as e:
                print(t("cli.web.error", error=e))
                return 1
            upgraded = True
        env = choose_port(env)  # 端口被占则换一个可用端口（不写配置）
        started = start(env)
        try:
            env = align_user(env)  # 换机后角色名可能与宿主用户名不同，在线复核并写标记
        except BootstrapError as e:
            print(t("cli.db.role_probe_failed", error=e))
        if upgraded:
            try:
                ensure_database(env)  # 把库里的 vector 扩展升到刚装好的版本
            except BootstrapError as e:
                print(t("cli.web.error", error=e))
                return 1
        print(
            t("cli.db.started", port=env.port, user=env.user)
            if started
            else t("cli.db.already_running", port=env.port, user=env.user)
        )
        return 0

    if action == "stop":
        print(t("cli.db.stopped") if stop(env) else t("cli.db.not_running"))
        return 0

    if action == "migrate":
        import importlib
        from contextlib import closing
        from pathlib import Path

        import aris
        from aris.store.db import connect
        from aris.store.migrate import MigrationError
        from aris.store.migrate import run as run_migrations

        # 组装根负责导入并登记全部 owner 的迁移：单跑本命令时不能只登记 CLI 链上的那几个
        for path in sorted((Path(aris.__file__).parent).glob("*/migrations.py")):
            module = importlib.import_module(f"aris.{path.parent.name}.migrations")
            register = getattr(module, "register_migrations", None)
            if callable(register):
                register()

        if not is_running(env):
            print(t("cli.db.error.not_running"))
            return 1
        try:
            with closing(connect(env)) as conn:
                done = run_migrations(conn)
        except MigrationError as e:
            print(t("cli.web.error", error=e))
            return 1
        done_sql = f"：{', '.join(done)}" if done else ""
        print(t("cli.db.migrated", count=len(done), suffix=done_sql))
        return 0

    if action == "psql":
        return subprocess.call([str(env.tool("psql")), *args.psql_args], env=env.tool_env())

    print(t("common.unknown_subcommand", command="db", value=action))
    return 1


def _extract_psql_passthrough(argv: list[str]) -> tuple[list[str], list[str]]:
    """摘出 `aris db psql` 之后的参数（原样透传，不参与 argparse）。

    argparse 的 REMAINDER 遇到 `-c` 这类以短横线开头的参数会报
    "unrecognized arguments"，故在解析前手工切分。
    """
    if len(argv) >= 2 and argv[0] == "db" and argv[1] == "psql":
        rest = argv[2:]
        if rest and rest[0] == "--":  # 允许 aris db psql -- -c "..."
            rest = rest[1:]
        return argv[:2], rest
    return argv, []
