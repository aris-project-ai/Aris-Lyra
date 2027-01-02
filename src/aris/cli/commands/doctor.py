""" "doctor 命令域：环境自检。"""

from __future__ import annotations

import argparse
import sys

from aris import __version__
from aris.i18n import t
from aris.infra.settings import get_settings

from ._common import _MIN_PYTHON


def _report_pgvector(env: object) -> None:
    """报告已装的 pgvector 版本，并与清单比对。

    为什么要单独报：pgvector 现在是**源码编译**安装的（conda-forge 落后于上游），
    它的版本必须与 PG 主版本配套。装错版本的表现是建 vector 列时才报错，
    到那时已经很难定位——所以在自检里直接说清楚。
    """
    from aris.infra.components import PGVECTOR

    prefix = getattr(env, "prefix", None)
    if prefix is None:
        return
    control = prefix / "share" / "extension" / "vector.control"
    if not control.is_file():
        print(t("cli.doctor.pg.vector_missing", expected=PGVECTOR.version))
        return
    installed = ""
    for line in control.read_text(encoding="utf-8").splitlines():
        if line.startswith("default_version"):
            installed = line.split("=", 1)[1].strip().strip("'\"")
            break
    if installed and installed != PGVECTOR.version:
        print(t("cli.doctor.pg.vector_mismatch", installed=installed, expected=PGVECTOR.version))
    else:
        print(t("cli.doctor.pg.vector_ok", installed=installed or "unknown"))


def _cmd_doctor(args: argparse.Namespace) -> int:
    """环境自检：Python 版本、C 扩展可用性、配置与数据目录（结果走 t()）。"""
    ok = True

    print(t("cli.info.version", version=__version__))
    print(t("common.python", version=sys.version.split()[0], min=_MIN_PYTHON))

    try:
        from aris.csrc import demo_available

        if demo_available():
            print(t("cli.doctor.csrc.loaded"))
        else:
            print(t("cli.doctor.csrc.missing"))
    except ImportError as e:  # 防御：csrc 模块本身异常时降级
        print(t("cli.doctor.csrc.error", error=e))

    from aris.infra import paths

    seeded = paths.seed_config()
    if seeded:
        print(t("cli.doctor.config.seeded", files=", ".join(seeded), dir=paths.config_dir()))
    else:
        print(t("cli.doctor.config.dir", dir=paths.config_dir()))
    if not paths.secrets_file().exists():
        print(t("cli.doctor.secrets.missing", path=paths.config_dir() / "secrets.toml"))

    settings = get_settings()
    print(t("common.data_dir", path=settings.data_dir))

    # data/ 分层（可迁移性 D14）：必须带的项缺了只提示——首次运行本来就没有
    from aris.infra.paths import CARRIED_PATHS, missing_carried

    missing = missing_carried(settings.data_dir)
    if missing:
        print(t("cli.doctor.layers.missing", names="、".join(missing)))
    else:
        print(t("cli.doctor.layers.ok", names="、".join(CARRIED_PATHS)))

    # 外部组件：清单钉的版本 vs 本机实际。PG 大版本不一致意味着必须重建 data/pgdata，
    # 不自动处理（数据无价），只在这里提示。
    from aris.infra.components import POSTGRESQL, ComponentsError, platform_key
    from aris.store.pgenv import detect

    try:
        print(t("cli.doctor.components.platform", platform=platform_key()))
    except ComponentsError as exc:
        print(t("cli.doctor.components.error", error=exc))
    env = detect()
    if env.initialized:
        version_file = env.pgdata / "PG_VERSION"
        try:
            installed = version_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            print(t("cli.doctor.pg.read_error", path=version_file, error=exc))
        else:
            expected_major = POSTGRESQL.version.split(".")[0]
            if installed.split(".")[0] != expected_major:
                print(
                    t(
                        "cli.doctor.pg.mismatch",
                        installed=installed,
                        expected=POSTGRESQL.version,
                    )
                )
            else:
                print(t("cli.doctor.pg.ok", installed=installed))
        _report_pgvector(env)

    # 模块状态：与 `aris serve` 共用同一份探针（不再各写一套自检）
    from aris.serve import probe_all

    outcomes = probe_all()
    for outcome in outcomes:
        print(outcome.line)
    failed_required = [o for o in outcomes if o.status == "failed" and o.step.level == "required"]
    if failed_required:
        print(t("cli.doctor.required_failed", count=len(failed_required)))
        ok = False

    # llm check 摘要（§7 T3）：只展示，不影响 doctor 退出码
    try:
        from aris.core.connection.llm.manage import providers_check

        issues = providers_check()
        if issues:
            print(t("cli.doctor.llm_summary", count=len(issues)))
            for level, message in issues:
                mark = "!" if level == "error" else "-"
                print(f"  {mark} {message}")
    except Exception as exc:  # noqa: BLE001 —— doctor 不因 llm 摘要失败而失败
        print(t("cli.doctor.llm_summary_error", error=exc))

    if ok:
        print(t("cli.doctor.passed"))
    return 0 if ok else 1
