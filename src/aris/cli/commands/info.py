""" "info / components 命令域：环境信息与组件清单。"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import cast

from aris import __version__
from aris.i18n import t
from aris.infra.settings import get_settings

from ._common import _MIN_PYTHON


def _cmd_info(args: argparse.Namespace) -> int:
    """版本 / 路径 / 模块开关等环境事实（只读；健康检查用 `aris doctor`）。"""
    from aris.infra import paths
    from aris.infra.branding import DATA_DIR_NAME
    from aris.infra.modules import MODULES, load_modules, resolve_modules

    env = os.environ.get("ARIS_DATA_DIR", "").strip()
    if env:
        source = t("cli.info.source.env", dir=env)
    elif paths._find_dev_root_via_cwd() is not None:
        source = t("cli.info.source.dev_cwd", dir=Path.cwd().resolve())
    elif paths._find_dev_root_via_file() is not None:
        source = t("cli.info.source.dev_file")
    else:
        source = t("cli.info.source.install", path=f"~/{DATA_DIR_NAME}")

    settings = get_settings()
    state = resolve_modules(load_modules())
    enabled = sum(1 for ok in state.enabled.values() if ok)
    print(t("cli.info.version", version=__version__))
    print(t("cli.info.python", version=sys.version.split()[0], min=_MIN_PYTHON))
    print(t("cli.info.data_dir", path=paths.data_root(), source=source))
    print(t("cli.info.config_dir", path=paths.config_dir()))
    print(t("cli.info.state_dir", path=paths.state_dir()))
    print(t("cli.info.logs_dir", path=paths.logs_dir()))
    print(t("cli.info.seed", path=paths.SEED_CONFIG_DIR))
    print(t("cli.info.providers", path=settings.llm_providers_file))
    print(t("cli.info.cwd", path=Path.cwd().resolve()))
    print(t("cli.info.modules", enabled=enabled, total=len(MODULES)))
    return 0


def _cmd_components(args: argparse.Namespace) -> int:
    """外部组件清单：版本 / 来源 / 校验值（只读）。"""
    import json

    from aris.infra.components import ComponentsError, all_components, as_dict, platform_key

    items = [as_dict(c) for c in all_components()]
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0

    try:
        current = platform_key()
    except ComponentsError:
        current = None

    print(t("cli.components.title"))
    for item in items:
        kind = item["kind"]
        if kind == "archive":
            print(t("cli.components.archive", id=item["id"], version=item["version"]))
            urls = cast(dict[str, str], item["urls"])
            digests = cast(dict[str, str], item["sha256"])
            for platform, url in urls.items():
                digest = digests.get(platform, t("cli.components.missing"))
                mark = t("cli.components.platform_mark") if platform == current else ""
                print(f"    {platform}{mark}")
                print(t("cli.components.url", url=url))
                print(t("cli.components.sha", digest=digest))
        elif kind == "conda":
            print(
                t(
                    "cli.components.conda",
                    id=item["id"],
                    version=item["version"],
                    channel=item["channel"],
                )
            )
        else:
            print(
                t(
                    "cli.components.model",
                    id=item["id"],
                    repo=item["repo"],
                    revision=item["revision"],
                    dim=item["dimension"],
                    license=item["license"],
                )
            )
    if current is None:
        print(t("cli.components.unsupported"))
    return 0


# TOML 里哪些键算密钥（只用于 `aris config show` 脱敏）
_SECRET_KEY_RE = re.compile(r"(?i)(api[_-]?key|token|secret|password|passwd|hmac)")
