""" "llm 命令域：list / check / test / fetch / missing。"""

from __future__ import annotations

import argparse
import sys

from aris.core.connection.llm.config import LLMModel, LLMProvider, ProviderConfig
from aris.i18n import t
from aris.infra.settings import get_settings, has_secret
from aris.service.core.llm import stream as bus_core_llm_stream
from aris.service.core.llm.providers import check as bus_core_llm_providers_check


def _provider_key_status(provider: LLMProvider) -> str:
    """提供方密钥状态文本：[就位] / [缺 key]。"""
    ref = f"[llm.{provider.id}] api_key"
    if has_secret("llm", provider.id, "api_key"):
        return t("cli.llm.key_ready", env=ref)
    return t("cli.llm.key_missing", env=ref)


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
    from aris.core.connection.llm import load_providers
    from aris.core.connection.llm.config import ProviderConfigError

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
            ref = f"{provider.id}/{m.id}"
            marker = ""
            if ref == default_model or ("/" not in default_model and m.id == default_model):
                marker = f"  {t('cli.llm.default_marker')}"
            else:
                for rank, fb in enumerate(providers.fallback_models, start=1):
                    if ref == fb:
                        marker = f"  {t('cli.llm.fallback_marker', rank=rank)}"
                        break
            caps = ", ".join(m.capabilities) if m.capabilities else "-"
            name_col = f"{m.id}{marker}".ljust(40)
            context = _format_context(m.context_length)
            print(t("cli.llm.model_row", name=name_col, caps=caps, context=context))
        if provider.origin == "local":
            print(t("cli.llm.local_provider"))
    print(t("cli.llm.default_model", model=default_model))
    return 0


def _cmd_llm_check(args: argparse.Namespace) -> int:
    """配置体检：重复 id / order 引用 / 缺 key / 默认模型，有问题非零退出。"""
    from aris.core.connection.llm import manage as _manage  # noqa: F401 —— 触发 llm.providers.* 注册
    from aris.core.connection.llm.config import ProviderConfigError

    try:
        issues = bus_core_llm_providers_check() or []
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
    from aris.core.connection.llm import LLMEngine, load_providers, plain_chat

    settings = get_settings()
    providers = load_providers(settings.llm_providers_file)
    LLMEngine(
        providers,
        timeout=settings.llm_fallback_timeout,
        first_token_stall=settings.llm_first_token_stall,
        error_mode=settings.llm_error_mode,
        error_text=settings.llm_error_text,
    )

    model_id = args.model or providers.default_model
    request = plain_chat(
        model_id=model_id,
        text=args.message or "hi",  # 缺省发一句打招呼（content=null 会被提供方 400）
        system=args.system,
    )
    print(t("cli.chat.prefix"), end="", flush=True)
    for delta in bus_core_llm_stream(request):
        print(delta, end="", flush=True)
    print()
    return 0


# ---------------------------------------------------------------------------
# aris llm fetch / aris llm missing list
# ---------------------------------------------------------------------------


def _series_prefix(model_id: str) -> str:
    """模型系列前缀：取 id 第一个 - 前段（如 claude-3 → claude）。"""
    return model_id.split("-", 1)[0] if "-" in model_id else model_id


def _pick_fetch_provider(providers: ProviderConfig, provider_id: str | None) -> LLMProvider | None:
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
    from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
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

    text_control = FormattedTextControl(HTML(""))

    def set_content() -> None:
        text_control.text = build_text()

    kb = KeyBindings()

    @kb.add("up", "k")
    def _(event: KeyPressEvent) -> None:
        nonlocal row
        row = (row - 1) % len(pages[page])
        set_content()

    @kb.add("down", "j")
    def _(event: KeyPressEvent) -> None:
        nonlocal row
        row = (row + 1) % len(pages[page])
        set_content()

    @kb.add(" ")
    def _(event: KeyPressEvent) -> None:
        mid = pages[page][row].id
        selected.symmetric_difference_update({mid})
        set_content()

    @kb.add("p")
    def _(event: KeyPressEvent) -> None:
        nonlocal page, row
        page = (page - 1) % len(pages)
        row = 0
        set_content()

    @kb.add("n")
    def _(event: KeyPressEvent) -> None:
        nonlocal page, row
        page = (page + 1) % len(pages)
        row = 0
        set_content()

    @kb.add("enter")
    def _(event: KeyPressEvent) -> None:
        nonlocal result
        result = selected
        event.app.exit()

    @kb.add("q", "c-q", "escape")
    def _(event: KeyPressEvent) -> None:
        event.app.exit()

    set_content()
    app: Application[None] = Application(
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
    from aris.core.connection.llm import load_providers
    from aris.core.connection.llm.config import ProviderConfigError
    from aris.core.connection.llm.errors import AuthError, LLMError
    from aris.core.connection.llm.fetch import (
        apply_sync,
        fetch_provider_models,
        missing_file_path,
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

    plan = plan_sync(provider, endpoint_ids)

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
    from aris.core.connection.llm.fetch import load_missing, missing_file_path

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
