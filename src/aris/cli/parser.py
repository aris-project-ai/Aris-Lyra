"""CLI argparse 解析器组装。"""

from __future__ import annotations

import argparse

from aris import __version__
from aris.i18n import t

from .commands.backup import _cmd_backup
from .commands.chat import _cmd_chat
from .commands.config import _cmd_config, _cmd_modules
from .commands.db import _cmd_db
from .commands.doctor import _cmd_doctor
from .commands.inference import _cmd_inference
from .commands.info import _cmd_components, _cmd_info
from .commands.knowledge import _cmd_knowledge
from .commands.llm import (
    _cmd_llm_check,
    _cmd_llm_fetch,
    _cmd_llm_list,
    _cmd_llm_missing,
    _cmd_llm_test,
)
from .commands.memory import _cmd_memory
from .commands.serve import _cmd_serve
from .commands.store import _cmd_store
from .commands.tools import _cmd_services, _cmd_tools
from .commands.web import _cmd_web


def build_parser() -> tuple[argparse.ArgumentParser, dict[str, argparse.ArgumentParser]]:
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

    p_memory = sub.add_parser("memory", help=t("cli.help.memory"))
    p_memory_sub = p_memory.add_subparsers(dest="memory_command")

    p_memory_rebuild = p_memory_sub.add_parser("rebuild-vectors", help=t("cli.help.memory.rebuild"))
    p_memory_rebuild.add_argument("--library", default="", help=t("cli.help.memory.library"))
    p_memory_rebuild.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    p_memory_rebuild.set_defaults(func=_cmd_memory)

    p_memory_convert = p_memory_sub.add_parser("convert", help=t("cli.help.memory.convert"))
    p_memory_convert.add_argument("--library", required=True, help=t("cli.help.memory.library"))
    p_memory_convert.add_argument(
        "--to", required=True, choices=("memory", "memory-lite"), help=t("cli.help.memory.to")
    )
    p_memory_convert.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    p_memory_convert.set_defaults(func=_cmd_memory)

    p_memory_cleanup = p_memory_sub.add_parser("cleanup-vectors", help=t("cli.help.memory.cleanup"))
    p_memory_cleanup.add_argument("--days", type=int, default=None, help=t("cli.help.memory.days"))
    p_memory_cleanup.set_defaults(func=_cmd_memory)

    p_memory_retired = p_memory_sub.add_parser("retired", help=t("cli.help.memory.retired"))
    p_memory_retired.add_argument("--library", default="", help=t("cli.help.memory.library"))
    p_memory_retired.set_defaults(func=_cmd_memory)
    p_memory.set_defaults(func=_cmd_memory, memory_command=None)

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
