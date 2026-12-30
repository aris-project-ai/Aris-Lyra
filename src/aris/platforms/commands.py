"""消息平台自己的 /# 指令表、帮助与入口。

通用控制动作委托 `chat.submit.control_reply`；平台专属指令与帮助在这里，
不带 TUI 的终端交互提示，也不复用 TUI 的 /#clear /#quit /#exit。
"""

from __future__ import annotations

from ..i18n import t
from ..infra.settings import has_secret

PLATFORM_COMMANDS: tuple[tuple[str, str], ...] = (
    ("/#help", "cli.chat.cmd.help"),
    ("/#new-s", "cli.chat.cmd.new_s"),
    ("/#new", "cli.chat.cmd.new"),
    ("/#model", "cli.chat.cmd.model"),
)


def platform_command_help() -> str:
    """平台帮助：只列平台指令，无 TUI 键位。"""
    rows = "\n".join(f"  {name:<10} {t(key)}" for name, key in PLATFORM_COMMANDS)
    return t("cli.chat.help.title") + rows


def _reachable(provider: object) -> bool:
    """配置可达性：本地投影或已配置密钥（不发起真实网络请求）。"""
    if getattr(provider, "origin", "") == "local":
        return True
    return has_secret("llm", getattr(provider, "id", ""), "api_key")


def _model_list(cid: str) -> str:
    """列允许模型：序号 + 可达性 + provider/model + 当前 / 默认标记。"""
    from ..chat.submit import _session_for

    session = _session_for(cid)
    providers = session.engine.providers
    models = providers.chat_models()
    default_model = providers.default_model
    by_id = {p.id: p for p in providers.providers}
    lines: list[str] = []
    for i, ref in enumerate(models, 1):
        provider = by_id.get(ref.split("/", 1)[0])
        mark = "✅" if provider is not None and _reachable(provider) else "❌"
        line = f"  {i}. {mark} {ref}"
        if ref == default_model:
            line += " " + t("cli.chat.default_marker")
        if ref == session.model_id:
            line += t("cli.chat.model_current_marker")
        lines.append(line)
    return t("cli.chat.model_list_title") + "\n".join(lines)


def _switch_model(cid: str, arg: str) -> str:
    """/#model <序号 | provider/model>：会话级切换并持久到角色绑定。"""
    from ..chat.submit import _session_for

    session = _session_for(cid)
    models = session.engine.providers.chat_models()
    arg = arg.strip()
    if arg.isdigit():
        index = int(arg)
        if not 1 <= index <= len(models):
            return t("cli.chat.model_index_invalid", index=index, count=len(models))
        return session.set_model(models[index - 1])
    if "/" in arg:
        allowed = set(models) | set(session.engine.providers.all_model_refs())
        if arg in allowed:
            return session.set_model(arg)
    return t("cli.chat.model_arg_invalid", arg=arg)


def dispatch_platform_command(cid: str, name: str, arg: str = "") -> str | None:
    """平台 /# 入口：返回直答文本；未命中返回 None（剥前缀当普通消息）。"""
    if name == "help":
        return platform_command_help()
    if name == "model":
        return _model_list(cid) if not arg.strip() else _switch_model(cid, arg)
    from ..chat.submit import control_reply

    return control_reply(cid, name, arg)
