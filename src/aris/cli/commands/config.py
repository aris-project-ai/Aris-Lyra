""" "config / modules 命令域：配置查看与模块开关。"""

from __future__ import annotations

import argparse
import re

from aris.i18n import t

# TOML 里哪些键算密钥（只用于 `aris config show` 脱敏）
_SECRET_KEY_RE = re.compile(r"(?i)(api[_-]?key|token|secret|password|passwd|hmac)")


def _mask_toml(text: str) -> str:
    """把 TOML 文本里的密钥值替换为 ***（逐行处理，保留原排版与注释）。"""
    masked: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            key = stripped.split("=", 1)[0].strip()
            if _SECRET_KEY_RE.search(key):
                indent = line[: len(line) - len(line.lstrip())]
                masked.append(f'{indent}{key} = "***"')
                continue
        masked.append(line)
    return "\n".join(masked)


def _config_names() -> list[str]:
    """全部配置文件名（种子模板 ∪ 用户目录里的 *.toml）。"""
    from aris.infra import paths

    names = {p.name for p in paths.SEED_CONFIG_DIR.glob("*.toml")}
    names |= {p.name for p in paths.config_dir().glob("*.toml")}
    return sorted(names)


def _cmd_config_profile(args: argparse.Namespace) -> int:
    """配置档管理：list / use / new / rename / rm（S4）。"""
    from aris.infra import profile

    action = getattr(args, "profile_command", None) or "list"

    try:
        if action == "list":
            infos = profile.list_profiles()
            if not infos:
                print(t("cli.profile.empty", dir=profile.config_root()))
                return 0
            print(t("cli.profile.list_header", dir=profile.config_root(), count=len(infos)))
            for info in infos:
                marks = []
                if info.is_active:
                    marks.append(t("cli.profile.active"))
                if info.is_default:
                    marks.append(t("cli.profile.default"))
                suffix = f"  [{' / '.join(marks)}]" if marks else ""
                print(t("cli.profile.list_row", cfid=info.cfid) + suffix)
            return 0

        if action == "use":
            profile.use_profile(args.cfid)
            print(t("cli.profile.used", cfid=args.cfid))
            print(t("cli.profile.restart_needed"))
            return 0

        if action == "new":
            info = profile.create_profile(args.cfid)
            print(t("cli.profile.created", cfid=info.cfid, path=info.path))
            return 0

        if action == "rename":
            profile.rename_profile(args.old, args.new)
            print(t("cli.profile.renamed", old=args.old, new=args.new))
            print(t("cli.profile.restart_needed"))
            return 0

        if action == "rm":
            profile.remove_profile(args.cfid)
            print(t("cli.profile.removed", cfid=args.cfid))
            return 0
    except profile.ProfileError as exc:
        print(t("cli.profile.error", error=exc))
        return 1

    print(t("common.unknown_subcommand", command="config profile", value=action))
    return 2


def _cmd_config(args: argparse.Namespace) -> int:
    """配置事实（只读）：path / list / show / validate / env，不写任何文件。"""
    from aris.infra import paths
    from aris.infra.toml import config_path

    command = args.config_command

    if command == "profile":
        return _cmd_config_profile(args)

    if command == "path":
        print(t("cli.config.path.header", dir=paths.config_dir()))
        for name in _config_names():
            user = paths.config_dir() / name
            if user.is_file():
                print(t("cli.config.path.user", name=name, path=user))
            else:
                seed = paths.seed_config_file(name)
                print(
                    t("cli.config.path.seed", name=name, path=seed or t("cli.config.path.missing"))
                )
        return 0

    if command == "list":
        for name in _config_names():
            user = paths.config_dir() / name
            resolved = config_path(name)
            source = t("cli.config.list.user") if user.is_file() else t("cli.config.list.seed")
            has_file = resolved is not None and resolved.is_file()
            size = f"{resolved.stat().st_size}" if has_file and resolved is not None else "-"
            print(
                t(
                    "cli.config.list.row",
                    name=name,
                    source=source,
                    size=size,
                    path=resolved or t("cli.config.path.missing"),
                )
            )
        return 0

    if command == "show":
        name = args.name if args.name.endswith(".toml") else f"{args.name}.toml"
        p = config_path(name)
        if p is None:
            print(t("cli.config.error.not_found", name=name))
            return 1
        print(f"# {p}")
        print(_mask_toml(p.read_text(encoding="utf-8")).rstrip())
        return 0

    if command == "validate":
        import tomllib

        from aris.infra.modules import MODULES, load_modules, resolve_modules

        errors: list[str] = []
        checked = 0
        for name in _config_names():
            for candidate in (paths.config_dir() / name, paths.seed_config_file(name)):
                if candidate is None or not candidate.is_file():
                    continue
                checked += 1
                try:
                    tomllib.loads(candidate.read_text(encoding="utf-8"))
                except (tomllib.TOMLDecodeError, OSError) as exc:
                    errors.append(f"{candidate}: {exc}")

        module_file = paths.config_dir() / "modules.toml"
        if module_file.is_file():
            try:
                table = tomllib.loads(module_file.read_text(encoding="utf-8")).get("modules")
            except (tomllib.TOMLDecodeError, OSError) as exc:
                errors.append(f"{module_file}: {exc}")
                table = None
            known = {spec.name for spec in MODULES}
            if table is None:
                errors.append(t("cli.config.validate.no_table", file=module_file))
            elif not isinstance(table, dict):
                errors.append(t("cli.config.validate.not_table", file=module_file))
            else:
                errors.extend(
                    t("cli.config.validate.unknown_module", file=module_file, name=name)
                    for name in sorted(set(table) - known)
                )
                errors.extend(
                    t("cli.config.validate.not_bool", file=module_file, name=name)
                    for name, value in table.items()
                    if not isinstance(value, bool)
                )
        state = resolve_modules(load_modules())
        errors.extend(
            t("cli.config.validate.module", name=name, reason=reason)
            for name, reason in state.reasons.items()
            if "依赖" in reason
        )

        if errors:
            for line in errors:
                print(t("cli.config.validate.problem", line=line))
            print(t("cli.config.validate.failed", checked=checked, errors=len(errors)))
            return 1
        print(t("cli.config.validate.ok", checked=checked))
        return 0

    if command == "env":
        from aris.infra.settings import get_settings

        for key, value in get_settings().model_dump().items():
            env_key = f"ARIS_{key.upper()}"
            shown = "***" if _SECRET_KEY_RE.search(key) else value
            print(f"{env_key}={shown}")
        print(t("cli.config.env.file", dir=paths.config_dir(), seed=paths.SEED_CONFIG_DIR))
        print(t("cli.config.env.secrets", path=paths.secrets_file()))
        return 0

    print(t("common.unknown_subcommand", command="config", value=command))
    return 2


def _cmd_modules(args: argparse.Namespace) -> int:
    """模块开关事实：list / status / enable / disable（写文件，下一次启动生效）。"""
    from aris.infra.modules import (
        MODULES,
        load_modules,
        resolve_modules,
        set_module_enabled,
        switch_warning,
    )

    command = args.modules_command

    if command in {"enable", "disable"}:
        if not args.name:
            print(t("cli.modules.error.usage", command=command))
            return 2
        enabled = command == "enable"
        try:
            path = set_module_enabled(args.name, enabled)
        except ValueError as exc:
            print(t("cli.web.error", error=exc))
            return 2
        print(t("cli.modules.written", path=path, name=args.name, value=str(enabled).lower()))
        warning = switch_warning(args.name, enabled)
        if warning:
            print(t("cli.modules.warning", warning=warning))
        print(t("cli.modules.next_start"))
        return 0

    cfg = load_modules()
    state = resolve_modules(cfg)

    if command == "status":
        for spec in MODULES:
            if state.enabled.get(spec.name, False):
                print(t("cli.modules.status.enabled", name=spec.name))
            else:
                print(
                    t(
                        "cli.modules.status.disabled",
                        name=spec.name,
                        reason=state.reasons.get(spec.name, ""),
                    )
                )
        blocked = [n for n, r in state.reasons.items() if "依赖" in r]
        if blocked:
            print(t("cli.modules.status.blocked_title"))
            for name in blocked:
                print(t("cli.modules.status.blocked_row", name=name, reason=state.reasons[name]))
        return 0

    print(t("cli.modules.list.header", count=len(MODULES)))
    for spec in MODULES:
        raw = getattr(cfg, spec.name, True)
        enabled = state.enabled.get(spec.name, False)
        mark = "✓" if enabled else "✗"
        deps = ",".join(spec.depends_on) or "-"
        steps = ",".join(spec.steps) or "-"
        print(
            t(
                "cli.modules.list.row",
                mark=mark,
                name=spec.name,
                raw=str(raw).lower(),
                deps=deps,
                steps=steps,
            )
        )
    return 0
