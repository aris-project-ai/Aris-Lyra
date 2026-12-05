"""CLI 入口（argparse 子命令式）。

用户可见文案一律走 `aris.i18n.t()`（v1：CLI 全量 zh-CN / en）；
日志消息不翻，仍用 loguru。
"""

import argparse
import os
import re
import sys
from pathlib import Path

from . import __version__
from .core import ServiceMissing
from .core.llm.config import LLMModel
from .i18n import set_locale, t
from .infra.logging import setup_logging
from .infra.settings import get_settings

# Python 最低版本（与 pyproject.toml 的 requires-python 对应）
_MIN_PYTHON = "3.14"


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

    from .infra import paths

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
    from .infra.paths import CARRIED_PATHS, missing_carried

    missing = missing_carried(settings.data_dir)
    if missing:
        print(t("cli.doctor.layers.missing", names="、".join(missing)))
    else:
        print(t("cli.doctor.layers.ok", names="、".join(CARRIED_PATHS)))

    # 外部组件：清单钉的版本 vs 本机实际。PG 大版本不一致意味着必须重建 data/pgdata，
    # 不自动处理（数据无价），只在这里提示。
    from .infra.components import POSTGRESQL, ComponentsError, platform_key
    from .store.pgenv import detect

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

    # 模块状态：与 `aris serve` 共用同一份探针（不再各写一套自检）
    from .serve import probe_all

    outcomes = probe_all()
    for outcome in outcomes:
        print(outcome.line)
    failed_required = [o for o in outcomes if o.status == "failed" and o.step.level == "required"]
    if failed_required:
        print(t("cli.doctor.required_failed", count=len(failed_required)))
        ok = False

    if ok:
        print(t("cli.doctor.passed"))
    return 0 if ok else 1


def _provider_key_status(provider) -> str:
    """提供方密钥状态文本：[就位] / [缺 key]。"""
    if os.environ.get(provider.api_key_env):
        return t("cli.llm.key_ready", env=provider.api_key_env)
    return t("cli.llm.key_missing", env=provider.api_key_env)


def _format_context(n: int | None) -> str:
    """把 tokens 数格式化为可读文本（200K / 1M / -）。"""
    if not n:
        return "-"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.0f}M"
    if n >= 1000:
        return f"{n // 1000}K"
    return str(n)


def _cmd_llm_list(args: argparse.Namespace) -> int:
    """列出全部提供方 + 模型 + 密钥状态 + 元数据，默认模型标 [默认]。"""
    from aris.core.llm import load_providers
    from aris.core.llm.config import ProviderConfigError

    settings = get_settings()
    try:
        providers = load_providers(settings.llm_providers_file)
    except ProviderConfigError as e:
        print(t("cli.llm.error.provider_missing", id=e))
        return 1
    default_model = providers.default_model

    for provider in providers.ordered_providers():
        print(t("cli.llm.provider", id=provider.id, name=provider.name))
        print(t("cli.llm.base_url", url=provider.base_url))
        print(
            t(
                "cli.llm.transport",
                transport=provider.api_format.value,
                key_status=_provider_key_status(provider),
            )
        )
        if not provider.models:
            print(t("cli.llm.models_empty"))
            continue
        print(t("cli.llm.models"))
        for m in provider.models:
            marker = f"  {t('llm.default_marker')}" if m.id == default_model else ""
            caps = ", ".join(m.capabilities) if m.capabilities else "-"
            name_col = f"{m.id}{marker}".ljust(40)
            context = _format_context(m.context_length)
            print(t("cli.llm.model_row", name=name_col, caps=caps, context=context))
    print(t("cli.llm.default_model", model=default_model))
    return 0


def _cmd_llm_check(args: argparse.Namespace) -> int:
    """配置体检：重复 id / order 引用 / 缺 key / 默认模型，有问题非零退出。"""
    from aris.core import call
    from aris.core.llm import manage as _manage  # noqa: F401 —— 触发 llm.providers.* 注册
    from aris.core.llm.config import ProviderConfigError

    try:
        issues = call("llm.providers.check") or []
    except ProviderConfigError as e:
        print(t("cli.llm.error.provider_missing", id=e))
        return 1
    if not issues:
        print(t("cli.llm.check_ok"))
        return 0
    for level, message in issues:
        print(t("cli.llm.check_issue", level=level, message=message))
    err_count = sum(1 for level, _ in issues if level == "error")
    return 1 if err_count else 0


def _cmd_llm_test(args: argparse.Namespace) -> int:
    """手动验证 LLM 连接：流式对话一次，展示 fallback / 错误处理。"""
    from aris.core import call
    from aris.core.llm import LLMEngine, load_providers, plain_chat

    settings = get_settings()
    providers = load_providers(settings.llm_providers_file)
    LLMEngine(
        providers,
        timeout=settings.llm_fallback_timeout,
        first_token_stall=settings.llm_first_token_stall,
        error_message=settings.llm_error_message,
    )

    model_id = args.model or providers.default_model
    request = plain_chat(
        model_id=model_id,
        text=args.message or "hi",  # 缺省发一句打招呼（content=null 会被提供方 400）
        system=args.system,
    )
    print(t("cli.chat.prefix"), end="", flush=True)
    for delta in call("llm.stream", request):
        print(delta, end="", flush=True)
    print()
    return 0


# ---------------------------------------------------------------------------
# aris llm fetch / aris llm missing list
# ---------------------------------------------------------------------------


def _series_prefix(model_id: str) -> str:
    """模型系列前缀：取 id 第一个 - 前段（如 claude-3 → claude）。"""
    return model_id.split("-", 1)[0] if "-" in model_id else model_id


def _pick_fetch_provider(providers, provider_id: str | None):
    """选择 fetch 目标提供方：显式指定 / default_model 所在 / order 第一个。"""
    if provider_id:
        for p in providers.providers:
            if p.id == provider_id:
                return p
        print(t("cli.llm.error.provider_missing", id=provider_id))
        return None
    default = providers.default_model
    if default:
        for p in providers.providers:
            if p.get_model(default):
                return p
    return providers.ordered_providers()[0]


def _run_candidate_picker(title: str, candidates: list[LLMModel]) -> set[str] | None:
    """按系列分组分页的勾选列表（prompt_toolkit）。

    按键：↑/↓ 或 j/k 移动，空格 勾选/取消，p/n 翻页，回车 确认，q/ESC 放弃。
    返回勾选的模型 id 集合；放弃返回 None。
    """
    from prompt_toolkit.application import Application
    from prompt_toolkit.formatted_text import HTML
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout.containers import HSplit, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.layout.layout import Layout

    groups: dict[str, list[LLMModel]] = {}
    for c in candidates:
        groups.setdefault(_series_prefix(c.id), []).append(c)
    pages = [sorted(v, key=lambda m: m.id) for _, v in sorted(groups.items())]
    selected: set[str] = set()
    page, row = 0, 0
    result: set[str] | None = None

    def meta_line(m: LLMModel) -> str:
        ctx = f"{m.context_length // 1000}K" if m.context_length else "-"
        caps = ",".join(m.capabilities) if m.capabilities else "-"
        return f"{m.name}  [ctx {ctx}]  [{caps}]"

    def build_text() -> str:
        items = pages[page]
        lines = [
            t("cli.picker.title", title=title),
            t(
                "cli.picker.page",
                page=page + 1,
                total=len(pages),
                series=_series_prefix(items[0].id),
                selected=len(selected),
            ),
            "",
        ]
        for i, m in enumerate(items):
            mark = "[x]" if m.id in selected else "[ ]"
            cursor = ">" if i == row else " "
            lines.append(f" {cursor}{mark} {m.id:<28} {meta_line(m)}")
        lines += ["", t("cli.picker.hint")]
        return "\n".join(lines)

    text_control = FormattedTextControl(HTML)

    def set_content() -> None:
        text_control.text = build_text()

    kb = KeyBindings()

    @kb.add("up", "k")
    def _(event):
        nonlocal row
        row = (row - 1) % len(pages[page])
        set_content()

    @kb.add("down", "j")
    def _(event):
        nonlocal row
        row = (row + 1) % len(pages[page])
        set_content()

    @kb.add(" ")
    def _(event):
        mid = pages[page][row].id
        selected.symmetric_difference_update({mid})
        set_content()

    @kb.add("p")
    def _(event):
        nonlocal page, row
        page = (page - 1) % len(pages)
        row = 0
        set_content()

    @kb.add("n")
    def _(event):
        nonlocal page, row
        page = (page + 1) % len(pages)
        row = 0
        set_content()

    @kb.add("enter")
    def _(event):
        nonlocal result
        result = selected
        event.app.exit()

    @kb.add("q", "c-q", "escape")
    def _(event):
        event.app.exit()

    set_content()
    app = Application(
        layout=Layout(HSplit([Window(text_control)])),
        key_bindings=kb,
        full_screen=True,
    )
    app.run()
    return result


def _cmd_llm_fetch(args: argparse.Namespace) -> int:
    """/models 同步：拉取 → 对比 → 勾选/对齐 → 写回（缺失模型记入只读记录）。

    默认 dry-run（只打印 diff 不落盘）；--write 才应用变更。
    """
    from aris.core.llm import load_providers
    from aris.core.llm.config import ProviderConfigError
    from aris.core.llm.errors import AuthError, LLMError
    from aris.core.llm.fetch import (
        apply_sync,
        fetch_provider_models,
        missing_file_path,
        modelsdev_load,
        plan_sync,
    )

    settings = get_settings()
    try:
        providers = load_providers(settings.llm_providers_file)
    except ProviderConfigError as e:
        print(t("cli.llm.error.provider_missing", id=e))
        return 1

    provider = _pick_fetch_provider(providers, args.provider_id)
    if provider is None:
        return 1

    print(t("cli.llm.fetch.fetching", provider=provider.id), flush=True)
    try:
        endpoint_ids = fetch_provider_models(provider)
    except (LLMError, AuthError) as e:
        print(t("cli.web.error", error=e))
        return 1
    print(t("cli.llm.fetch.endpoint_count", count=len(endpoint_ids)))

    modelsdev = modelsdev_load(settings.data_dir, refresh=args.refresh)
    plan = plan_sync(provider, endpoint_ids, modelsdev)

    # ---- 打印 diff ----
    d = plan.diff
    print(t("cli.llm.fetch.compare", provider=provider.id, count=len(provider.models)))
    print(t("cli.llm.fetch.added", count=len(d.added)))
    for mid in d.added:
        print(f"    + {mid}")
    print(t("cli.llm.fetch.kept", count=len(d.kept)))
    if d.missing:
        print(t("cli.llm.fetch.missing", count=len(d.missing)))
        for mid in d.missing:
            print(f"    - {mid}")

    if not args.write:
        print(t("cli.llm.fetch.dry_run"))
        return 0

    # ---- 选择要添加的候选 ----
    selected: set[str] | None
    if args.add:
        wanted = set(args.add.split(","))
        selected = {c.id for c in plan.candidates if c.id in wanted}
        missing_wanted = wanted - {c.id for c in plan.candidates}
        if missing_wanted:
            print(t("cli.llm.error.add_not_candidate", items=sorted(missing_wanted)))
    elif sys.stdin.isatty() and plan.candidates:
        picked = _run_candidate_picker(f"{provider.id}", plan.candidates)
        if picked is None:
            print(t("cli.llm.fetch.aborted"))
            return 0
        selected = picked
    else:
        selected = {c.id for c in plan.candidates}

    if args.delete:
        selected -= set(args.delete.split(","))

    keep = set(args.keep.split(",")) if args.keep else set()

    # ---- 应用 ----
    recorded = apply_sync(
        plan,
        sorted(selected),
        cfg=providers,
        providers_path=settings.llm_providers_file,
        keep=sorted(keep),
    )
    print(t("cli.llm.fetch.written", path=settings.llm_providers_file))
    print(t("cli.llm.fetch.selected", items=sorted(selected)))
    print(t("cli.llm.fetch.removed", items=sorted(set(d.missing) - keep)))
    print(t("cli.llm.fetch.kept_list", items=sorted(keep)))
    print(t("cli.llm.fetch.backup", path=f"{settings.llm_providers_file}.bak"))
    print(t("cli.llm.fetch.missing_record", path=missing_file_path(), count=len(recorded)))
    return 0


def _cmd_llm_missing(args: argparse.Namespace) -> int:
    """缺失模型记录：只读列出同步后从端点消失的模型。"""
    from aris.core.llm.fetch import load_missing, missing_file_path

    entries = load_missing()
    path = missing_file_path()
    if not entries:
        print(t("cli.llm.missing.empty", path=path))
        return 0

    print(t("cli.llm.missing.list", count=len(entries), path=path))
    for e in entries:
        print(t("cli.llm.missing.row", provider=e.provider, model=e.model, date=e.last_seen))
    print(t("cli.llm.missing.note"))
    return 0


def _web_password_set() -> int:
    """交互式设置 WebUI 密码，写入 secrets.toml 的哈希（0600）。"""
    import getpass

    from .webui.secrets_store import write_password_hash

    password = getpass.getpass(t("cli.web.password_prompt"))
    if not password:
        print(t("cli.web.password_empty"))
        return 1
    confirm = getpass.getpass(t("cli.web.password_confirm"))
    if password != confirm:
        print(t("cli.web.password_mismatch"))
        return 1
    path = write_password_hash(password)
    print(t("cli.web.password_written", path=path))
    print(t("cli.web.password_restart"))
    return 0


def _web_password_clear() -> int:
    """删除 WebUI 密码（退回免鉴权模式，强制回环）。"""
    from .webui.secrets_store import clear_password

    changed = clear_password()
    print(t("cli.web.password_cleared") if changed else t("cli.web.password_not_set"))
    return 0


def _cmd_web(args: argparse.Namespace) -> int:
    """WebUI 入口：

    - `aris web password set|clear`：管理登录密码（写 secrets.toml 哈希）；
    - 否则启动管理后台（组装走 serve.assemble()，端口探测归 webui 模块）。
    """
    action = getattr(args, "web_password_command", None)
    if action == "set":
        return _web_password_set()
    if action == "clear":
        return _web_password_clear()

    from .serve import assemble
    from .webui import start_server

    assemble()
    try:
        start_server(host=args.host, port=args.port)
    except RuntimeError as exc:  # 端口冲突等：给出可读错误而不是栈
        print(t("cli.web.error", error=exc))
        return 1
    return 0


def _split_step_names(raw: str | None) -> list[str] | None:
    """把 `--only a,b` 拆成步骤名列表（去空、去重、保序）。"""
    if not raw:
        return None
    return list(dict.fromkeys(name.strip() for name in raw.split(",") if name.strip()))


def _cmd_serve(args: argparse.Namespace) -> int:
    """一键启动各模块（组装根 / 启动编排；前台运行，Ctrl-C 停止）。"""
    from .serve import serve

    try:
        return serve(
            only=_split_step_names(args.only),
            skip=_split_step_names(args.skip),
            dry_run=args.dry_run,
        )
    except ValueError as exc:  # 步骤名写错：直接报错，不猜用户意图
        print(t("cli.serve.error.unknown_step", error=exc))
        return 2


def _cmd_chat(args: argparse.Namespace) -> int:
    # `aris chat reindex`：JSONL → PG 重建（维护命令，走隐藏别名入口）
    if getattr(args, "message", None) == "reindex":
        from aris.chat.history import ReindexLocked, reindex_maintenance

        try:
            print(reindex_maintenance(getattr(args, "session", None)))
        except ReindexLocked as e:
            print(t("cli.web.error", error=e))
            return 1
        return 0
    # 历史命令名 `chat` 仍指向这里（隐藏别名，见 _build_parser）
    """文字对话：有消息参数走单次问答，无参数进入交互循环。

    v1.0 M1：引擎 / 工具注册表 / agent loop 不再在这里自建，走组装根
    `serve.assemble()` 建好的**进程级运行时**（会话与它共享一份）。
    """
    from aris.behavior.runtime import get_runtime
    from aris.chat import ChatSession
    from aris.serve import assemble

    settings = get_settings()
    assemble()  # 幂等；顺带注册 character / skills 等模块级服务
    session = ChatSession(
        runtime=get_runtime(),
        model_id=args.model,  # None → 用 providers 的默认模型
        system_prompt=args.system,  # None 时使用 character 人设（提示词工程）
        data_dir=settings.data_dir,
        thinking=args.thinking,
        tools_enabled=not args.no_tools,
    )
    if args.message:
        print(t("cli.chat.prefix"), end="", flush=True)
        for delta in session.ask(args.message):
            print(delta, end="", flush=True)
        print()
        return 0
    return session.repl()


def _db_env_summary(env) -> str:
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

        env = choose_port(env)  # 端口被占则换一个可用端口（不写配置）
        started = start(env)
        try:
            env = align_user(env)  # 换机后角色名可能与宿主用户名不同，在线复核并写标记
        except BootstrapError as e:
            print(t("cli.db.role_probe_failed", error=e))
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
        from contextlib import closing

        from aris.store.db import connect
        from aris.store.migrate import MigrationError
        from aris.store.migrate import run as run_migrations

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


def _cmd_knowledge(args: argparse.Namespace) -> int:
    """知识库：add / list / remove / search / reindex。"""
    from aris.infra.modules import module_enabled

    if not module_enabled("knowledge"):
        print(t("cli.knowledge.error.disabled"))
        return 1

    from aris.knowledge import KnowledgeError, get_service

    service = get_service()
    action = args.knowledge_command

    try:
        if action == "add":
            outcomes = service.ingest(args.paths)
            for item in outcomes:
                tail = f"  ({item['reason']})" if item["reason"] else ""
                print(
                    t(
                        "cli.knowledge.add.row",
                        status=item["status"],
                        chunks=item["chunks"],
                        path=item["path"],
                        tail=tail,
                    )
                )
            print(t("cli.knowledge.add.done", count=len(outcomes)))
            return 0

        if action == "list":
            sources = service.list_sources()
            if not sources:
                print(t("cli.knowledge.list.empty"))
                return 0
            for item in sources:
                print(
                    t(
                        "cli.knowledge.list.row",
                        chunks=item["chunks"],
                        bytes=item["bytes"],
                        path=item["source_path"],
                    )
                )
            print(t("cli.knowledge.list.done", count=len(sources)))
            return 0

        if action == "remove":
            info = service.remove(args.path)
            if info["removed"]:
                print(
                    t("cli.knowledge.remove.done", path=info["source_path"], count=info["chunks"])
                )
            else:
                print(t("cli.knowledge.remove.missing", path=info["source_path"]))
            return 0

        if action == "search":
            result = service.search(args.query, limit=args.top_k)
            if not result["results"]:
                print(t("cli.knowledge.search.empty"))
                return 0
            for hit in result["results"]:
                heading = f" › {hit['heading_path']}" if hit["heading_path"] else ""
                print(
                    t(
                        "cli.knowledge.search.row",
                        id=hit["id"],
                        path=hit["source_path"],
                        heading=heading,
                        distance=f"{hit['distance']:.4f}",
                    )
                )
                print("    " + hit["content"][:200].replace("\n", " "))
            return 0

        if action == "reindex":
            print(t("cli.knowledge.reindex.done", detail=service.ensure_index()))
            return 0
    except KnowledgeError as e:
        print(t("cli.web.error", error=e))
        return 1

    print(t("common.unknown_subcommand", command="knowledge", value=action))
    return 1


def _cmd_store(args: argparse.Namespace) -> int:
    """store 模块调试命令：info（配置 + 自检）/ embed（编码文本）。"""
    from aris.infra.modules import module_enabled

    if not module_enabled("store"):
        print(t("cli.store.error.disabled"))
        return 1

    from aris.store.conf import get_store_config
    from aris.store.embedding import EmbeddingError, get_provider

    cfg = get_store_config()

    if args.store_command == "info":
        print(
            t(
                "cli.store.info.summary",
                provider=cfg.embedding_provider,
                model=cfg.local_model,
                batch=cfg.batch_size,
                truncate=cfg.truncate_dim or "-",
            )
        )
        provider = get_provider()
        print(t("cli.store.info.dim", dim=provider.dimension))
        try:
            vectors = provider.embed(["维度探针"])
        except EmbeddingError as e:
            print(t("cli.web.error", error=e))
            return 1
        print(t("cli.store.info.ok", dim=len(vectors[0])))
        return 0

    texts = list(args.text)
    if not texts and not sys.stdin.isatty():
        texts = [line for line in sys.stdin.read().splitlines() if line.strip()]
    if not texts:
        print(t("cli.store.error.no_text"))
        return 1

    try:
        vectors = get_provider().embed(texts)
    except EmbeddingError as e:
        print(t("cli.web.error", error=e))
        return 1
    for text, vec in zip(texts, vectors, strict=True):
        preview = ", ".join(f"{v:+.4f}" for v in vec[:5])
        print(t("cli.store.embed.row", dim=len(vec), preview=preview, text=text[:40]))
    return 0


def _cmd_inference(args: argparse.Namespace) -> int:
    """inference 命令：status / hardware / runtime list|install|remove。

    `status` 与 `hardware` 只读；`runtime install` 会真的装 venv（需联网）。
    """
    import json

    action = args.inference_command
    if action == "status":
        return _inference_status(args, json_module=json)
    if action == "hardware":
        return _inference_hardware(args, json_module=json)
    if action == "backends":
        return _inference_backends(args, json_module=json)
    if action == "runtime":
        return _inference_runtime(args)
    if action == "models":
        return _inference_models(args)
    if action == "load":
        return _inference_load(args)
    if action == "unload":
        return _inference_unload(args)
    if action == "ps":
        return _inference_ps(args, json_module=json)
    print(t("common.unknown_subcommand", command="inference", value=action))
    return 2


def _inference_status(args: argparse.Namespace, *, json_module) -> int:
    """`aris inference status`：模块事实（只读）。"""
    from aris.infra.modules import module_enabled

    if not module_enabled("inference"):
        print(t("cli.inference.disabled"))
        return 1

    from aris.inference.service import status

    info = status()
    if getattr(args, "json", False):
        print(json_module.dumps(info, ensure_ascii=False, indent=2))
        return 0

    runtime = info["runtime"]
    models = info["models"]
    cpu = info["cpu"]
    cfg = info["config"]
    print(t("cli.inference.header"))
    print(t("cli.inference.module_row", state=t("cli.inference.module_on")))
    if runtime["exists"]:
        print(t("cli.inference.runtime_row", path=runtime["path"], count=runtime["entries"]))
    else:
        print(t("cli.inference.runtime_missing", path=runtime["path"]))
    print(t("cli.inference.models_row", path=models["path"], count=models["entries"]))
    print(t("cli.inference.cpu_row", cores=cpu["cores"], threads=cpu["threads"]))
    offline = t("cli.inference.offline_on" if cfg["offline"] else "cli.inference.offline_off")
    print(t("cli.inference.source_row", source=cfg["download_source"], offline=offline))
    default = cfg["default_embedding_model"] or t("cli.inference.not_set")
    print(t("cli.inference.default_embedding_row", model=default))
    runtimes = info.get("runtimes") or []
    if runtimes:
        print(t("cli.inference.runtime_list_header", count=len(runtimes)))
        for item in runtimes:
            mark = t("cli.inference.runtime_current") if item["current"] else ""
            print(
                t(
                    "cli.inference.runtime_list_row",
                    backend=item["backend"],
                    variant=item["variant"],
                    version=item["version"],
                    mark=mark,
                )
            )
    return 0


def _inference_hardware(args: argparse.Namespace, *, json_module) -> int:
    """`aris inference hardware`：GPU / 磁盘 / CPU 探测（只读，不落盘）。"""
    from aris.inference.service import hardware

    info = hardware()
    if getattr(args, "json", False):
        print(json_module.dumps(info, ensure_ascii=False, indent=2))
        return 0
    gpu = info["gpu"]
    if gpu["available"]:
        print(t("cli.inference.gpu_row", kind=gpu["kind"], name=gpu["name"]))
        if gpu["total_mb"]:
            print(t("cli.inference.gpu_vram", total=gpu["total_mb"], free=gpu["free_mb"]))
    else:
        print(t("cli.inference.gpu_none", detail=gpu["detail"]))
    print(
        t(
            "cli.inference.disk_row",
            free=info["disk_free_mb"],
            path=info.get("runtime_root", ""),
        )
    )
    cpu = info["cpu"]
    print(t("cli.inference.cpu_row", cores=cpu["cores"], threads=cpu["threads"]))
    return 0


def _inference_error(exc: BaseException) -> str:
    """把 inference 的异常翻成一句人话；没有错误码就原样给技术细节。"""
    from aris.i18n import error_text

    code = str(getattr(exc, "code", "") or "")
    message = str(exc)
    if not code:
        return message
    # 有码时：人话 + 技术细节（细节对排查不可少，放同一行）
    human = error_text(code, message)
    return human if human == message else f"{human}（{message}）"


def _inference_load(args: argparse.Namespace) -> int:
    """`aris inference load <model>`：加载到内存（预算不足报 device.oom 并列出可卸载项）。"""
    from aris.inference.scheduler import BudgetExceeded, ModelAlreadyLoaded
    from aris.inference.service import model_load

    try:
        info = model_load(
            args.model_id,
            artifact_id=args.artifact,
            mode="explicit" if args.keep else "on_demand",
            forced=args.force,
        )
    except ModelAlreadyLoaded as exc:
        print(t("cli.inference.already_loaded", model=exc.model.model_id if exc.model else ""))
        return 0
    except BudgetExceeded as exc:
        print(t("cli.inference.budget_exceeded", detail=exc))
        for item in exc.unloadable:
            print(t("cli.inference.unloadable_row", model=item["model"], mb=item["vram_mb"]))
        print(t("cli.inference.force_hint"))
        return 1
    except RuntimeError as exc:
        print(t("cli.inference.error", error=_inference_error(exc)))
        return 1
    print(t("cli.inference.loaded", model=info["model"], state=info["state"]))
    return 0


def _inference_unload(args: argparse.Namespace) -> int:
    """`aris inference unload <model>`：从内存卸载。"""
    from aris.inference.service import model_unload

    if not model_unload(args.model_id):
        print(t("cli.inference.not_loaded", model=args.model_id))
        return 1
    print(t("cli.inference.unloaded", model=args.model_id))
    return 0


def _inference_ps(args: argparse.Namespace, *, json_module) -> int:
    """`aris inference ps`：在内存的模型与预算。"""
    from aris.inference.service import scheduler_snapshot

    info = scheduler_snapshot()
    if getattr(args, "json", False):
        print(json_module.dumps(info, ensure_ascii=False, indent=2))
        return 0
    budget = info["budget_mb"] or t("cli.inference.budget_unset")
    print(t("cli.inference.ps_header", used=info["used_mb"], budget=budget))
    if not info["models"]:
        print(t("cli.inference.ps_empty"))
        return 0
    for model in info["models"]:
        mark = t("cli.inference.ps_forced") if model["forced"] else ""
        print(
            t(
                "cli.inference.ps_row",
                model=model["model"],
                state=model["state"],
                mode=model["mode"],
                mb=model["vram_mb"],
                idle=model["idle_s"],
                mark=mark,
            )
        )
    return 0


def _inference_backends(args: argparse.Namespace, *, json_module) -> int:
    """`aris inference backends`：列出后端 × 变体与各自的包 / 设备要求。

    这是「我该装哪个变体」的唯一查询入口（CLI ≥ WebUI）：
    ONNX 与 llama.cpp 的变体名不同，页面和外设都靠这份清单对齐。
    """
    from aris.inference.backends import BACKENDS
    from aris.inference.runtime.detect import detect_gpu, variant_available

    gpu = detect_gpu()
    rows: list[dict[str, object]] = []
    for name, spec in sorted(BACKENDS.items()):
        for variant, v_spec in spec.variants.items():
            ok, why = variant_available(variant, gpu)
            rows.append(
                {
                    "backend": name,
                    "variant": variant,
                    "default": variant == spec.default_variant,
                    "formats": list(spec.formats),
                    "capabilities": list(spec.capabilities),
                    "device": v_spec.device,
                    "packages": list(v_spec.packages),
                    "index_url": v_spec.index_url,
                    "estimated_mb": v_spec.estimated_mb,
                    "installable": ok,
                    "detail": why,
                }
            )
    if getattr(args, "json", False):
        print(json_module.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print(t("cli.inference.backends_header", gpu=gpu.name or gpu.detail))
    for row in rows:
        mark = t("cli.inference.backends_default") if row["default"] else ""
        state = (
            t("cli.inference.backends_ok")
            if row["installable"]
            else t("cli.inference.backends_blocked")
        )
        print(
            t(
                "cli.inference.backends_row",
                backend=row["backend"],
                variant=row["variant"],
                device=row["device"],
                size=row["estimated_mb"],
                mark=mark,
                state=state,
            )
        )
        if not row["installable"]:
            print(t("cli.inference.backends_reason", detail=row["detail"]))
    return 0


def _inference_runtime(args: argparse.Namespace) -> int:
    """`aris inference runtime list|install|remove`：运行时供给。"""
    from aris.inference.service import runtime_install, runtime_list, runtime_remove

    action = getattr(args, "runtime_command", None) or "list"
    if action == "list":
        items = runtime_list()
        if not items:
            print(t("cli.inference.runtime_empty"))
            return 0
        print(t("cli.inference.runtime_list_header", count=len(items)))
        for item in items:
            mark = t("cli.inference.runtime_current") if item["current"] else ""
            broken = t("cli.inference.runtime_broken") if item["broken"] else ""
            print(
                t(
                    "cli.inference.runtime_list_row",
                    backend=item["backend"],
                    variant=item["variant"],
                    version=item["version"],
                    mark=mark + broken,
                )
            )
        return 0

    if action == "install":
        try:
            result = runtime_install(
                args.backend, variant=args.variant, version=args.version, force=args.force
            )
        except (ValueError, RuntimeError) as exc:
            print(t("cli.inference.error", error=_inference_error(exc)))
            return 1
        if result.get("created"):
            print(
                t("cli.inference.runtime_installed", path=result["path"], detail=result["detail"])
            )
        else:
            print(t("cli.inference.runtime_reused", path=result["path"], detail=result["detail"]))
        if result.get("previous"):
            print(t("cli.inference.runtime_previous", path=result["previous"]))
        return 0

    if action == "remove":
        try:
            removed = runtime_remove(args.backend, variant=args.variant)
        except (ValueError, RuntimeError) as exc:
            print(t("cli.inference.error", error=_inference_error(exc)))
            return 1
        if not removed:
            print(t("cli.inference.runtime_nothing_removed"))
            return 0
        for path in removed:
            print(t("cli.inference.runtime_removed", path=path))
        return 0

    print(t("common.unknown_subcommand", command="inference runtime", value=action))
    return 2


def _inference_models(args: argparse.Namespace) -> int:
    """`aris inference models list|recommended|remove`：本地模型目录。"""
    import json

    from aris.inference.catalog import models, recommended

    action = getattr(args, "models_command", None) or "list"

    if action == "recommended":
        items = list(recommended.RECOMMENDED)
        if not items:
            print(t("cli.inference.models_no_recommended"))
            return 0
        print(t("cli.inference.models_recommended_header", count=len(items)))
        for item in items:
            print(
                t(
                    "cli.inference.models_recommended_row",
                    name=item.display_name,
                    model_id=item.model_id,
                    license=item.license,
                    dimension=item.dimension,
                )
            )
            print(t("cli.inference.models_recommended_note", notes=item.notes))
        return 0

    if action == "list":
        entries = models.list_entries()
        if getattr(args, "json", False):
            print(json.dumps([e.as_dict() for e in entries], ensure_ascii=False, indent=2))
            return 0
        if not entries:
            print(t("cli.inference.models_empty", root=models.models_root()))
            return 0
        print(t("cli.inference.models_header", root=models.models_root(), count=len(entries)))
        from aris.inference.runtime.layout import current_version

        for entry in entries:
            artifact = entry.artifact()
            detail = (
                t(
                    "cli.inference.models_artifact",
                    fmt=artifact.format,
                    quant=artifact.quantization or "-",
                    size=f"{artifact.total_bytes / 1024 / 1024:.1f} MB",
                )
                if artifact is not None
                else t("cli.inference.models_no_artifact")
            )
            # 四层（S5 §4）：模型 → 量化版本 → 推理后端 → 运行时变体
            layers = []
            for backend in entry.backends_of(artifact) if artifact else ():
                variant = current_version(backend, "cpu")
                layers.append(f"{backend}/{variant or '-'}")
            if layers:
                detail += "  ·  " + ", ".join(layers)
            mark = (
                t("cli.inference.models_verified")
                if entry.verified
                else t("cli.inference.models_unverified")
            )
            print(
                t(
                    "cli.inference.models_list_row",
                    name=entry.display_name or entry.id,
                    kind=entry.kind,
                    mark=mark,
                    detail=detail,
                )
            )
        return 0

    if action == "add":
        from aris.inference.service import model_add_custom, model_add_recommended

        if not models.valid_model_id(args.model_id):
            print(t("cli.inference.models_bad_id", model=args.model_id))
            return 2
        try:
            if args.repo or args.file:
                # 自定义模型：元信息必须由调用方给全（embedding 的维度推不出来）
                meta: dict[str, object] = {}
                if args.dimension:
                    meta["dimension"] = args.dimension
                if args.pooling:
                    meta["pooling"] = args.pooling
                if args.max_length:
                    meta["max_length"] = args.max_length
                if args.query_prefix:
                    meta["query_prefix"] = args.query_prefix
                if args.document_prefix:
                    meta["document_prefix"] = args.document_prefix
                result = model_add_custom(
                    args.model_id,
                    kind=args.kind,
                    display_name=args.name or "",
                    source=args.repo or "",
                    filename=args.remote_file or "",
                    local_path=args.file or "",
                    quantization=args.quantization or "",
                    sha256=args.sha256 or "",
                    meta=meta,
                )
            else:
                result = model_add_recommended(args.model_id)
        except (ValueError, RuntimeError) as exc:
            print(t("cli.inference.error", error=_inference_error(exc)))
            return 1
        print(
            t(
                "cli.inference.models_added",
                model=result["model"],
                dimension=result["dimension"],
                pooling=result["pooling"],
                path=result["path"],
            )
        )
        return 0

    if action == "remove":
        try:
            removed = models.remove_entry(args.model_id, force=args.force)
        except models.CatalogError as exc:
            print(t("cli.inference.error", error=_inference_error(exc)))
            return 1
        if not removed:
            print(t("cli.inference.models_not_found", model=args.model_id))
            return 1
        print(t("cli.inference.models_removed", model=args.model_id))
        return 0

    print(t("common.unknown_subcommand", command="inference models", value=action))
    return 2


def _cmd_tools(args: argparse.Namespace) -> int:
    """tools 命令：list —— agent 工具面清单（registry 全量 + 状态 + 来源）。"""
    import json

    from aris.behavior.runtime import get_runtime
    from aris.serve import assemble

    assemble()
    try:
        runtime = get_runtime()
    except Exception as exc:  # noqa: BLE001 —— 组装降级时给明确报错而非裸 traceback
        print(t("cli.tools.unavailable", error=exc))
        return 1

    items = runtime.registry.items()
    failures = runtime.registry.declaration_failures
    if getattr(args, "json", False):
        payload = [
            {
                "name": tool.definition.name,
                "enabled": tool.enabled,
                "owner": tool.owner or "behavior",
                "description": tool.definition.description,
            }
            for tool in items
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    visible = sum(1 for tool in items if tool.enabled)
    print(
        t(
            "cli.tools.summary",
            total=len(items),
            visible=visible,
            failed=len(failures),
        )
    )
    for tool in items:
        desc = tool.definition.description.replace("\n", " ")
        status = t("cli.tools.status_on") if tool.enabled else t("cli.tools.status_off")
        print(
            t(
                "cli.tools.row",
                name=tool.definition.name,
                status=status,
                owner=tool.owner or "behavior",
                desc=desc[:76],
            )
        )
    for provider, error in failures:
        print(t("cli.tools.declaration_failed", provider=provider, error=error))
    return 0


def _cmd_services(args: argparse.Namespace) -> int:
    """services 命令：list —— 打印全部已注册的 CMCB 总线服务（按模块分组排序）。

    必须先 `assemble()`：多数服务由模块 import / 引擎构造时自注册，只 import
    `aris.core` 会看到一张残缺的表（实测 28 vs 装配后 57）。
    """
    from aris.core import services
    from aris.serve import assemble

    assemble()
    names = sorted(services())
    print(t("cli.services.summary", count=len(names)))
    for name in names:
        prefix = name.split(".", 1)[0]
        print(t("cli.services.row", prefix=prefix, name=name))
    return 0


def _cmd_backup(args: argparse.Namespace) -> int:
    """备份与恢复：create / list / restore / delete / verify（S3）。"""
    from pathlib import Path

    from aris.backup import BackupError
    from aris.backup.service import (
        backups_dir,
        create_backup,
        delete_backup,
        list_backups,
        restore_backup,
        verify_backup,
    )

    action = args.backup_command

    try:
        if action == "create":
            result = create_backup(full=args.full, notes=args.notes or "", force=args.force)
            print(t("cli.backup.created", path=result.path))
            print(t("cli.backup.created_meta", size=result.info.size_bytes, files=result.info.name))
            if result.excluded:
                print(t("cli.backup.excluded", names=", ".join(result.excluded)))
            print(t("cli.backup.duration", seconds=f"{result.duration_s:.1f}"))
            return 0

        if action == "list":
            infos = list_backups()
            if not infos:
                print(t("cli.backup.empty", dir=backups_dir()))
                return 0
            print(t("cli.backup.list_header", dir=backups_dir(), count=len(infos)))
            for info in infos:
                print(
                    t(
                        "cli.backup.list_row",
                        name=info.name,
                        size=info.size_bytes,
                        version=info.app_version,
                        full="full" if info.full else "lite",
                        notes=info.notes,
                    )
                )
            return 0

        if action == "restore":
            package = Path(args.path)
            if not args.yes:
                print(t("cli.backup.restore_warning", path=package))
                answer = input(t("cli.backup.confirm"))
                if answer.strip().lower() not in ("y", "yes"):
                    print(t("cli.backup.cancelled"))
                    return 0
            result = restore_backup(package)
            print(t("cli.backup.restored", path=result.restored_from))
            if result.pre_restore_snapshot:
                print(t("cli.backup.snapshot", path=result.pre_restore_snapshot))
            for warning in result.warnings:
                print(t("cli.backup.warning", text=warning))
            return 0

        if action == "delete":
            delete_backup(Path(args.path))
            print(t("cli.backup.deleted", path=args.path))
            return 0

        if action == "verify":
            warnings = verify_backup(Path(args.path))
            print(t("cli.backup.verified", path=args.path))
            for warning in warnings:
                print(t("cli.backup.warning", text=warning))
            return 0
    except BackupError as exc:
        print(t("cli.backup.error", error=exc))
        return 1

    print(t("common.unknown_subcommand", command="backup", value=action))
    return 2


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


def _cmd_info(args: argparse.Namespace) -> int:
    """版本 / 路径 / 模块开关等环境事实（只读；健康检查用 `aris doctor`）。"""
    from .infra import paths
    from .infra.modules import MODULES, load_modules, resolve_modules
    from .infra.settings import get_settings

    env = os.environ.get("ARIS_DATA_DIR", "").strip()
    if env:
        source = t("cli.info.source.env", dir=env)
    elif paths._find_dev_root_via_cwd() is not None:
        source = t("cli.info.source.dev_cwd", dir=Path.cwd().resolve())
    elif paths._find_dev_root_via_file() is not None:
        source = t("cli.info.source.dev_file")
    else:
        source = t("cli.info.source.install", path="~/.aris-project")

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

    from .infra.components import ComponentsError, all_components, as_dict, platform_key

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
            for platform, url in item["urls"].items():
                digest = item["sha256"].get(platform, t("cli.components.missing"))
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
    from .infra import paths

    names = {p.name for p in paths.SEED_CONFIG_DIR.glob("*.toml")}
    names |= {p.name for p in paths.config_dir().glob("*.toml")}
    return sorted(names)


def _cmd_config_profile(args: argparse.Namespace) -> int:
    """配置档管理：list / use / new / rename / rm（S4）。"""
    from .infra import profile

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
    from .infra import paths
    from .infra.toml import config_path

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

        from .infra.modules import MODULES, load_modules, resolve_modules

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
        from .infra.settings import get_settings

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
    from .infra.modules import (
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


def _build_parser() -> tuple[argparse.ArgumentParser, dict[str, argparse.ArgumentParser]]:
    """构建顶层 argparse 解析器与子命令解析器表（每次调用都重新构建）。"""
    parser = argparse.ArgumentParser(prog="aris", description=t("cli.app.description"))
    parser.add_argument("--version", action="version", version=f"Aris {__version__}")
    parser.add_argument("--verbose", action="store_true", help=t("cli.help.verbose"))
    sub = parser.add_subparsers(dest="command")

    p_doctor = sub.add_parser("doctor", help=t("cli.help.doctor"))
    p_doctor.set_defaults(func=_cmd_doctor)

    p_info = sub.add_parser("info", help=t("cli.help.info"))
    p_info.set_defaults(func=_cmd_info)

    p_components = sub.add_parser("components", help=t("cli.help.components"))
    p_components_sub = p_components.add_subparsers(dest="components_command")
    p_components_list = p_components_sub.add_parser("list", help=t("cli.help.components.list"))
    p_components_list.add_argument(
        "--json", action="store_true", help=t("cli.help.components.json")
    )
    p_components_list.set_defaults(func=_cmd_components)
    p_components.set_defaults(func=_cmd_components, components_command="list")

    p_config = sub.add_parser("config", help=t("cli.help.config"))
    p_config_sub = p_config.add_subparsers(dest="config_command")
    p_config_path = p_config_sub.add_parser("path", help=t("cli.help.config.path"))
    p_config_path.set_defaults(func=_cmd_config)
    p_config_list = p_config_sub.add_parser("list", help=t("cli.help.config.list"))
    p_config_list.set_defaults(func=_cmd_config)
    p_config_show = p_config_sub.add_parser("show", help=t("cli.help.config.show"))
    p_config_show.add_argument("name", help=t("cli.help.config.show.name"))
    p_config_show.set_defaults(func=_cmd_config)
    p_config_validate = p_config_sub.add_parser("validate", help=t("cli.help.config.validate"))
    p_config_validate.set_defaults(func=_cmd_config)
    p_config_env = p_config_sub.add_parser("env", help=t("cli.help.config.env"))
    p_config_env.set_defaults(func=_cmd_config)
    p_config_profile = p_config_sub.add_parser("profile", help=t("cli.help.config.profile"))
    p_config_profile_sub = p_config_profile.add_subparsers(dest="profile_command")
    p_config_profile_list = p_config_profile_sub.add_parser(
        "list", help=t("cli.help.config.profile.list")
    )
    p_config_profile_list.set_defaults(func=_cmd_config)
    p_config_profile_use = p_config_profile_sub.add_parser(
        "use", help=t("cli.help.config.profile.use")
    )
    p_config_profile_use.add_argument("cfid", help=t("cli.help.config.profile.cfid"))
    p_config_profile_use.set_defaults(func=_cmd_config)
    p_config_profile_new = p_config_profile_sub.add_parser(
        "new", help=t("cli.help.config.profile.new")
    )
    p_config_profile_new.add_argument("cfid", help=t("cli.help.config.profile.cfid"))
    p_config_profile_new.set_defaults(func=_cmd_config)
    p_config_profile_rename = p_config_profile_sub.add_parser(
        "rename", help=t("cli.help.config.profile.rename")
    )
    p_config_profile_rename.add_argument("old", help=t("cli.help.config.profile.old"))
    p_config_profile_rename.add_argument("new", help=t("cli.help.config.profile.new_cfid"))
    p_config_profile_rename.set_defaults(func=_cmd_config)
    p_config_profile_rm = p_config_profile_sub.add_parser(
        "rm", help=t("cli.help.config.profile.rm")
    )
    p_config_profile_rm.add_argument("cfid", help=t("cli.help.config.profile.cfid"))
    p_config_profile_rm.set_defaults(func=_cmd_config)
    p_config_profile.set_defaults(func=_cmd_config, profile_command="list")

    p_config.set_defaults(func=_cmd_config, config_command="list")

    p_modules = sub.add_parser("modules", help=t("cli.help.modules"))
    p_modules_sub = p_modules.add_subparsers(dest="modules_command")
    p_modules_list = p_modules_sub.add_parser("list", help=t("cli.help.modules.list"))
    p_modules_list.set_defaults(func=_cmd_modules)
    p_modules_status = p_modules_sub.add_parser("status", help=t("cli.help.modules.status"))
    p_modules_status.set_defaults(func=_cmd_modules)
    p_modules_enable = p_modules_sub.add_parser("enable", help=t("cli.help.modules.enable"))
    p_modules_enable.add_argument("name", help=t("cli.help.modules.name"))
    p_modules_enable.set_defaults(func=_cmd_modules)
    p_modules_disable = p_modules_sub.add_parser("disable", help=t("cli.help.modules.disable"))
    p_modules_disable.add_argument("name", help=t("cli.help.modules.name_same"))
    p_modules_disable.set_defaults(func=_cmd_modules)
    p_modules.set_defaults(func=_cmd_modules, modules_command="list")

    p_llm = sub.add_parser("llm", help=t("cli.help.llm"))
    p_llm_test = p_llm.add_subparsers(dest="llm_command")
    p_list = p_llm_test.add_parser("list", help=t("cli.help.llm.list"))
    p_list.set_defaults(func=_cmd_llm_list)
    p_check = p_llm_test.add_parser("check", help=t("cli.help.llm.check"))
    p_check.set_defaults(func=_cmd_llm_check)
    p_test = p_llm_test.add_parser("test", help=t("cli.help.llm.test"))
    p_test.add_argument("--model", default=None, help=t("cli.help.llm.model"))
    p_test.add_argument("--message", default=None, help=t("cli.help.llm.message"))
    p_test.add_argument("--system", default=None, help=t("cli.help.llm.system"))
    p_test.set_defaults(func=_cmd_llm_test)

    p_fetch = p_llm_test.add_parser("fetch", help=t("cli.help.llm.fetch"))
    p_fetch.add_argument(
        "provider_id", nargs="?", default=None, help=t("cli.help.llm.fetch.provider")
    )
    p_fetch.add_argument("--refresh", action="store_true", help=t("cli.help.llm.fetch.refresh"))
    p_fetch.add_argument("--write", action="store_true", help=t("cli.help.llm.fetch.write"))
    p_fetch.add_argument("--add", default=None, help=t("cli.help.llm.fetch.add"))
    p_fetch.add_argument("--keep", default=None, help=t("cli.help.llm.fetch.keep"))
    p_fetch.add_argument("--delete", default=None, help=t("cli.help.llm.fetch.delete"))
    p_fetch.set_defaults(func=_cmd_llm_fetch)

    p_missing = p_llm_test.add_parser("missing", help=t("cli.help.llm.missing"))
    p_missing_sub = p_missing.add_subparsers(dest="missing_command")
    p_missing_list = p_missing_sub.add_parser("list", help=t("cli.help.llm.missing.list"))
    p_missing_list.set_defaults(func=_cmd_llm_missing)

    p_retired = p_llm_test.add_parser("retired", help=t("cli.help.llm.retired"))
    p_retired.set_defaults(func=_cmd_llm_missing)

    # `tui`：全屏终端对话（开发调试入口）。历史命令名 `chat` 保留为隐藏别名，
    # 以免脚本与肌肉记忆一夜之间全断；`--help` 里只露 `tui`。
    p_chat = sub.add_parser("tui", help=t("cli.help.tui"))
    p_chat.add_argument("message", nargs="?", help=t("cli.help.tui.message"))
    p_chat.add_argument("--model", default=None, help=t("cli.help.llm.model"))
    p_chat.add_argument("--system", default=None, help=t("cli.help.tui.system"))
    p_chat.add_argument("--thinking", action="store_true", help=t("cli.help.tui.thinking"))
    p_chat.add_argument("--no-tools", action="store_true", help=t("cli.help.tui.no_tools"))
    p_chat.set_defaults(func=_cmd_chat)

    p_chat_alias = sub.add_parser("chat", help=argparse.SUPPRESS)
    p_chat_alias.add_argument("message", nargs="?", help=argparse.SUPPRESS)
    p_chat_alias.add_argument("--session", default=None, help=argparse.SUPPRESS)
    p_chat_alias.add_argument("--model", default=None, help=argparse.SUPPRESS)
    p_chat_alias.add_argument("--system", default=None, help=argparse.SUPPRESS)
    p_chat_alias.add_argument("--thinking", action="store_true", help=argparse.SUPPRESS)
    p_chat_alias.add_argument("--no-tools", action="store_true", help=argparse.SUPPRESS)
    p_chat_alias.set_defaults(func=_cmd_chat)

    p_web = sub.add_parser("web", help=t("cli.help.web"))
    p_web.add_argument("--host", default=None, help=t("cli.help.web.host"))
    p_web.add_argument("--port", default=None, type=int, help=t("cli.help.web.port"))
    p_web_sub = p_web.add_subparsers(dest="web_command")
    p_web_password = p_web_sub.add_parser("password", help=t("cli.help.web.password"))
    p_web_password_sub = p_web_password.add_subparsers(dest="web_password_command")
    p_web_password_set = p_web_password_sub.add_parser("set", help=t("cli.help.web.password_set"))
    p_web_password_set.add_argument(
        "--stdin", action="store_true", help=t("cli.help.web.password_stdin")
    )
    p_web_password_set.set_defaults(func=_cmd_web)
    p_web_password_clear = p_web_password_sub.add_parser(
        "clear", help=t("cli.help.web.password_clear")
    )
    p_web_password_clear.set_defaults(func=_cmd_web)
    p_web_password.set_defaults(func=_cmd_web, web_password_command="")
    p_web.set_defaults(func=_cmd_web)

    p_serve = sub.add_parser(
        "serve",
        help=t("cli.help.serve"),
        description=t("cli.help.serve.description"),
    )
    p_serve.add_argument("--only", default=None, help=t("cli.help.serve.only"))
    p_serve.add_argument("--skip", default=None, help=t("cli.help.serve.skip"))
    p_serve.add_argument("--dry-run", action="store_true", help=t("cli.help.serve.dry_run"))
    p_serve.set_defaults(func=_cmd_serve)

    p_db = sub.add_parser("db", help=t("cli.help.db"))
    p_db_sub = p_db.add_subparsers(dest="db_command")
    p_db_init = p_db_sub.add_parser("init", help=t("cli.help.db.init"))
    p_db_init.set_defaults(func=_cmd_db)
    p_db_start = p_db_sub.add_parser("start", help=t("cli.help.db.start"))
    p_db_start.set_defaults(func=_cmd_db)
    p_db_stop = p_db_sub.add_parser("stop", help=t("cli.help.db.stop"))
    p_db_stop.set_defaults(func=_cmd_db)
    p_db_status = p_db_sub.add_parser("status", help=t("cli.help.db.status"))
    p_db_status.add_argument("--no-probe", action="store_true", help=t("cli.help.db.no_probe"))
    p_db_status.set_defaults(func=_cmd_db)
    p_db_migrate = p_db_sub.add_parser("migrate", help=t("cli.help.db.migrate"))
    p_db_migrate.set_defaults(func=_cmd_db)
    p_db_psql = p_db_sub.add_parser("psql", help=t("cli.help.db.psql"))
    p_db_psql.set_defaults(func=_cmd_db, psql_args=[])

    p_store = sub.add_parser("store", help=t("cli.help.store"))
    p_store_sub = p_store.add_subparsers(dest="store_command")
    p_store_info = p_store_sub.add_parser("info", help=t("cli.help.store.info"))
    p_store_info.set_defaults(func=_cmd_store)
    p_store_embed = p_store_sub.add_parser("embed", help=t("cli.help.store.embed"))
    p_store_embed.add_argument("text", nargs="*", help=t("cli.help.store.text"))
    p_store_embed.set_defaults(func=_cmd_store)

    p_kb = sub.add_parser("knowledge", help=t("cli.help.knowledge"))
    p_kb_sub = p_kb.add_subparsers(dest="knowledge_command")
    p_kb_add = p_kb_sub.add_parser("add", help=t("cli.help.knowledge.add"))
    p_kb_add.add_argument("paths", nargs="+", help=t("cli.help.knowledge.paths"))
    p_kb_add.set_defaults(func=_cmd_knowledge)
    p_kb_list = p_kb_sub.add_parser("list", help=t("cli.help.knowledge.list"))
    p_kb_list.set_defaults(func=_cmd_knowledge)
    p_kb_remove = p_kb_sub.add_parser("remove", help=t("cli.help.knowledge.remove"))
    p_kb_remove.add_argument("path", help=t("cli.help.knowledge.path"))
    p_kb_remove.set_defaults(func=_cmd_knowledge)
    p_kb_search = p_kb_sub.add_parser("search", help=t("cli.help.knowledge.search"))
    p_kb_search.add_argument("query", help=t("cli.help.knowledge.query"))
    p_kb_search.add_argument("--top-k", type=int, default=None, help=t("cli.help.knowledge.top_k"))
    p_kb_search.set_defaults(func=_cmd_knowledge)
    p_kb_reindex = p_kb_sub.add_parser("reindex", help=t("cli.help.knowledge.reindex"))
    p_kb_reindex.set_defaults(func=_cmd_knowledge)

    p_tools = sub.add_parser("tools", help=t("cli.help.tools"))
    p_tools_sub = p_tools.add_subparsers(dest="tools_command")
    p_tools_list = p_tools_sub.add_parser("list", help=t("cli.help.tools.list"))
    p_tools_list.add_argument("--json", action="store_true", help=t("cli.tools.json"))
    p_tools_list.set_defaults(func=_cmd_tools)

    p_backup = sub.add_parser("backup", help=t("cli.help.backup"))
    p_backup_sub = p_backup.add_subparsers(dest="backup_command")
    p_backup_create = p_backup_sub.add_parser("create", help=t("cli.help.backup.create"))
    p_backup_create.add_argument("--full", action="store_true", help=t("cli.help.backup.full"))
    p_backup_create.add_argument("--force", action="store_true", help=t("cli.help.backup.force"))
    p_backup_create.add_argument("--notes", default="", help=t("cli.help.backup.notes"))
    p_backup_create.set_defaults(func=_cmd_backup)
    p_backup_list = p_backup_sub.add_parser("list", help=t("cli.help.backup.list"))
    p_backup_list.set_defaults(func=_cmd_backup)
    p_backup_restore = p_backup_sub.add_parser("restore", help=t("cli.help.backup.restore"))
    p_backup_restore.add_argument("path", help=t("cli.help.backup.path"))
    p_backup_restore.add_argument("-y", "--yes", action="store_true", help=t("cli.help.backup.yes"))
    p_backup_restore.set_defaults(func=_cmd_backup)
    p_backup_delete = p_backup_sub.add_parser("delete", help=t("cli.help.backup.delete"))
    p_backup_delete.add_argument("path", help=t("cli.help.backup.path"))
    p_backup_delete.set_defaults(func=_cmd_backup)
    p_backup_verify = p_backup_sub.add_parser("verify", help=t("cli.help.backup.verify"))
    p_backup_verify.add_argument("path", help=t("cli.help.backup.path"))
    p_backup_verify.set_defaults(func=_cmd_backup)
    p_backup.set_defaults(func=_cmd_backup, backup_command="list")

    p_inference = sub.add_parser("inference", help=t("cli.help.inference"))
    p_inference_sub = p_inference.add_subparsers(dest="inference_command")
    p_inference_status = p_inference_sub.add_parser("status", help=t("cli.help.inference.status"))
    p_inference_status.add_argument("--json", action="store_true", help=t("cli.inference.json"))
    p_inference_status.set_defaults(func=_cmd_inference)
    p_inference_hw = p_inference_sub.add_parser("hardware", help=t("cli.help.inference.hardware"))
    p_inference_hw.add_argument("--json", action="store_true", help=t("cli.inference.json"))
    p_inference_hw.set_defaults(func=_cmd_inference)

    p_inference_backends = p_inference_sub.add_parser(
        "backends", help=t("cli.help.inference.backends")
    )
    p_inference_backends.add_argument("--json", action="store_true", help=t("cli.inference.json"))
    p_inference_backends.set_defaults(func=_cmd_inference)

    p_inference_runtime = p_inference_sub.add_parser(
        "runtime", help=t("cli.help.inference.runtime")
    )
    p_inference_runtime_sub = p_inference_runtime.add_subparsers(dest="runtime_command")
    p_rt_list = p_inference_runtime_sub.add_parser(
        "list", help=t("cli.help.inference.runtime_list")
    )
    p_rt_list.set_defaults(func=_cmd_inference)
    p_rt_install = p_inference_runtime_sub.add_parser(
        "install", help=t("cli.help.inference.runtime_install")
    )
    p_rt_install.add_argument("backend", help=t("cli.help.inference.backend"))
    # 变体名随后端而变（ONNX 用 cpu/cuda/openvino/directml，llama.cpp 用 cpu/cu124/rocm72/vulkan），
    # 所以不在 argparse 里写死 choices，交给后端自己校验并列出可选值。
    p_rt_install.add_argument("--variant", default=None, help=t("cli.help.inference.variant"))
    p_rt_install.add_argument(
        "--version", default=None, help=t("cli.help.inference.runtime_version")
    )
    p_rt_install.add_argument(
        "--force", action="store_true", help=t("cli.help.inference.runtime_force")
    )
    p_rt_install.set_defaults(func=_cmd_inference)
    p_rt_remove = p_inference_runtime_sub.add_parser(
        "remove", help=t("cli.help.inference.runtime_remove")
    )
    p_rt_remove.add_argument("backend", help=t("cli.help.inference.backend"))
    p_rt_remove.add_argument("--variant", default=None, help=t("cli.help.inference.variant"))
    p_rt_remove.set_defaults(func=_cmd_inference)
    p_inference_runtime.set_defaults(func=_cmd_inference, runtime_command="list")

    p_inf_load = p_inference_sub.add_parser("load", help=t("cli.help.inference.load"))
    p_inf_load.add_argument("model_id", help=t("cli.help.inference.model_id"))
    p_inf_load.add_argument("--artifact", default=None, help=t("cli.help.inference.artifact"))
    p_inf_load.add_argument("--keep", action="store_true", help=t("cli.help.inference.keep"))
    p_inf_load.add_argument("--force", action="store_true", help=t("cli.help.inference.force"))
    p_inf_load.set_defaults(func=_cmd_inference)
    p_inf_unload = p_inference_sub.add_parser("unload", help=t("cli.help.inference.unload"))
    p_inf_unload.add_argument("model_id", help=t("cli.help.inference.model_id"))
    p_inf_unload.set_defaults(func=_cmd_inference)
    p_inf_ps = p_inference_sub.add_parser("ps", help=t("cli.help.inference.ps"))
    p_inf_ps.add_argument("--json", action="store_true", help=t("cli.inference.json"))
    p_inf_ps.set_defaults(func=_cmd_inference)

    p_inference_models = p_inference_sub.add_parser("models", help=t("cli.help.inference.models"))
    p_models_sub = p_inference_models.add_subparsers(dest="models_command")
    p_models_list = p_models_sub.add_parser("list", help=t("cli.help.inference.models_list"))
    p_models_list.add_argument("--json", action="store_true", help=t("cli.inference.json"))
    p_models_list.set_defaults(func=_cmd_inference)
    p_models_rec = p_models_sub.add_parser(
        "recommended", help=t("cli.help.inference.models_recommended")
    )
    p_models_rec.set_defaults(func=_cmd_inference)
    p_models_add = p_models_sub.add_parser("add", help=t("cli.help.inference.models_add"))
    p_models_add.add_argument("model_id", help=t("cli.help.inference.model_id"))
    p_models_add.add_argument(
        "--kind",
        default="chat",
        choices=["chat", "embedding", "decision"],
        help=t("cli.help.inference.kind"),
    )
    p_models_add.add_argument("--name", default=None, help=t("cli.help.inference.name"))
    p_models_add.add_argument("--repo", default=None, help=t("cli.help.inference.repo"))
    p_models_add.add_argument(
        "--remote-file", default=None, help=t("cli.help.inference.remote_file")
    )
    p_models_add.add_argument("--file", default=None, help=t("cli.help.inference.local_file"))
    p_models_add.add_argument(
        "--quantization", default=None, help=t("cli.help.inference.quantization")
    )
    p_models_add.add_argument("--sha256", default=None, help=t("cli.help.inference.sha256"))
    p_models_add.add_argument(
        "--dimension", type=int, default=None, help=t("cli.help.inference.dimension")
    )
    p_models_add.add_argument("--pooling", default=None, help=t("cli.help.inference.pooling"))
    p_models_add.add_argument(
        "--max-length", type=int, default=None, help=t("cli.help.inference.max_length")
    )
    p_models_add.add_argument(
        "--query-prefix", default=None, help=t("cli.help.inference.query_prefix")
    )
    p_models_add.add_argument(
        "--document-prefix", default=None, help=t("cli.help.inference.document_prefix")
    )
    p_models_add.set_defaults(func=_cmd_inference)
    p_models_rm = p_models_sub.add_parser("remove", help=t("cli.help.inference.models_remove"))
    p_models_rm.add_argument("model_id", help=t("cli.help.inference.model_id"))
    p_models_rm.add_argument(
        "--force", action="store_true", help=t("cli.help.inference.models_rm_force")
    )
    p_models_rm.set_defaults(func=_cmd_inference)
    p_inference_models.set_defaults(func=_cmd_inference, models_command="list")
    p_inference.set_defaults(func=_cmd_inference, inference_command="status")

    p_services = sub.add_parser("services", help=t("cli.help.services"))
    p_services_sub = p_services.add_subparsers(dest="services_command")
    p_services_list = p_services_sub.add_parser("list", help=t("cli.help.services.list"))
    p_services_list.set_defaults(func=_cmd_services)

    parsers = {
        "llm": p_llm,
        "db": p_db,
        "store": p_store,
        "knowledge": p_kb,
        "tools": p_tools,
        "services": p_services,
        "backup": p_backup,
        "inference": p_inference,
    }
    return parser, parsers


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口。"""
    set_locale()
    parser, parsers = _build_parser()

    # `db psql` 之后的参数不参与 argparse（-c 这类选项会被误判），解析前先摘出
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parse_argv, psql_args = _extract_psql_passthrough(raw_argv)
    args = parser.parse_args(parse_argv)
    if psql_args:
        args.psql_args = psql_args
    settings = get_settings()
    # doctor / db / store / knowledge / serve / web 是环境与运维命令，始终显示 INFO
    # 级别——serve 的启动清单本身就是输出，web 的监听地址也要看得见
    ops_commands = (
        "doctor",
        "db",
        "store",
        "knowledge",
        "serve",
        "web",
        "tools",
        "services",
        "backup",
        "inference",
    )
    console_level = "INFO" if (args.verbose or args.command in ops_commands) else None
    # chat 命令默认不向控制台输出日志——全屏 TUI 由 prompt_toolkit 接管终端，
    # loguru 直接写 stderr 会破坏渲染（spinner 残留、界面错位）；日志仍写文件。
    # --verbose 可强制开启，用于联调排查。
    console = not (args.command in ("tui", "chat") and not args.verbose)
    setup_logging(
        settings.log_level,
        settings.data_dir,
        console=console,
        console_level=console_level,
    )

    if args.command is None:
        parser.print_help()
        return 0

    # 注册模块级总线服务（各模块在 import 时自注册；此处只挂轻量模块）
    # v0.4.4 W3：按 modules.toml 开关，关闭的模块不 import（注册即 import）
    import importlib

    from .infra.modules import load_modules, resolve_modules

    _state = resolve_modules(load_modules())
    for _name, _import_path in _state.import_paths():
        if _name in {"store", "knowledge", "backup", "inference"}:
            _module = importlib.import_module(_import_path)
            _register = getattr(_module, "register", None)
            if callable(_register):
                _register()

    sub_attr = {
        "llm": "llm_command",
        "db": "db_command",
        "store": "store_command",
        "knowledge": "knowledge_command",
        "tools": "tools_command",
        "services": "services_command",
        "backup": "backup_command",
        "inference": "inference_command",
    }
    for name, attr in sub_attr.items():
        if args.command == name and getattr(args, attr, None) is None:
            parsers[name].print_help()
            return 0

    try:
        return args.func(args)
    except ServiceMissing as exc:
        # 装配 bug / 拼错：给可读错误 + 非零退出，不裸 traceback
        print(t("cli.common.service_missing", error=exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
