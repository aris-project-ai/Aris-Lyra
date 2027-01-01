"""CLI argparse 解析器组装。"""

from __future__ import annotations

import argparse

from aris import __version__
from aris.i18n import t

from .commands.autorun import _cmd_autorun
from .commands.backup import _cmd_backup
from .commands.character import _cmd_character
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
from .commands.platforms import _cmd_platforms
from .commands.serve import _cmd_serve
from .commands.skills import _cmd_skills
from .commands.store import _cmd_store
from .commands.tools import _cmd_services, _cmd_tools
from .commands.web import _cmd_web


def _mount_memory(sub: argparse._SubParsersAction) -> None:
    """挂 `aris memory` 全部子命令(内容 / 人物 / 笔记 / 运维)。"""
    p_memory = sub.add_parser("memory", help=t("cli.help.memory"))
    p_memory_sub = p_memory.add_subparsers(dest="memory_command")

    def _add(name: str, help_key: str) -> argparse.ArgumentParser:
        return p_memory_sub.add_parser(name, help=t(help_key))

    def _library(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--library", default="", help=t("cli.help.memory.library"))

    def _cid(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--cid", default="", help=t("cli.help.memory.cid"))

    p = _add("list", "cli.help.memory.list")
    _library(p)
    _cid(p)
    p.add_argument("--kind", default="", help=t("cli.help.memory.kind"))
    p.add_argument("--preset", default="", help=t("cli.help.memory.preset"))
    p.add_argument("--limit", type=int, default=20, help=t("cli.help.memory.limit"))
    p.set_defaults(func=_cmd_memory)

    p = _add("search", "cli.help.memory.search")
    p.add_argument("query", help=t("cli.help.memory.query"))
    _library(p)
    _cid(p)
    p.add_argument("--scope", choices=("refined", "raw"), default="refined")
    p.add_argument("--limit", type=int, default=5, help=t("cli.help.memory.limit"))
    p.set_defaults(func=_cmd_memory)

    p = _add("recall", "cli.help.memory.recall")
    _library(p)
    _cid(p)
    p.add_argument("--limit", type=int, default=2, help=t("cli.help.memory.limit"))
    p.set_defaults(func=_cmd_memory)

    p = _add("open", "cli.help.memory.open")
    p.add_argument("entry_id", help=t("cli.help.memory.entry_id"))
    _library(p)
    _cid(p)
    p.set_defaults(func=_cmd_memory)

    p = _add("timeline", "cli.help.memory.timeline")
    _library(p)
    _cid(p)
    p.add_argument("--recompute", action="store_true", help=t("cli.help.memory.recompute"))
    p.set_defaults(func=_cmd_memory)

    p = _add("set-weight", "cli.help.memory.set_weight")
    p.add_argument("entry_id", help=t("cli.help.memory.entry_id"))
    p.add_argument("weight", type=int, help=t("cli.help.memory.weight"))
    _library(p)
    _cid(p)
    p.set_defaults(func=_cmd_memory)

    for name, key in (("mark-important", "mark_important"), ("pin", "pin")):
        p = _add(name, f"cli.help.memory.{key}")
        p.add_argument("entry_id", help=t("cli.help.memory.entry_id"))
        _library(p)
        _cid(p)
        p.set_defaults(func=_cmd_memory)

    p = _add("hide", "cli.help.memory.hide")
    p.add_argument("entry_id", help=t("cli.help.memory.entry_id"))
    p.add_argument(
        "--visibility",
        choices=("normal", "private", "sealed", "hidden"),
        default="hidden",
        help=t("cli.help.memory.visibility"),
    )
    _library(p)
    _cid(p)
    p.set_defaults(func=_cmd_memory)

    p = _add("purge", "cli.help.memory.purge")
    p.add_argument("entry_id", help=t("cli.help.memory.entry_id"))
    _library(p)
    _cid(p)
    p.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    p.set_defaults(func=_cmd_memory)

    p = _add("migrate", "cli.help.memory.migrate")
    _library(p)
    p.set_defaults(func=_cmd_memory)

    # ---- 人物 / 事实
    p_people = _add("entities", "cli.help.memory.entities")
    p_people_sub = p_people.add_subparsers(dest="people_command")
    p = p_people_sub.add_parser("list", help=t("cli.help.memory.entities.list"))
    _library(p)
    _cid(p)
    p.add_argument("--with-card", action="store_true", help=t("cli.help.memory.with_card"))
    p.set_defaults(func=_cmd_memory)
    p = p_people_sub.add_parser("merge", help=t("cli.help.memory.entities.merge"))
    p.add_argument("canonical", help=t("cli.help.memory.canonical"))
    p.add_argument("others", nargs="+", help=t("cli.help.memory.others"))
    _library(p)
    _cid(p)
    p.set_defaults(func=_cmd_memory)
    p = p_people_sub.add_parser("rename", help=t("cli.help.memory.entities.rename"))
    p.add_argument("entity_id", help=t("cli.help.memory.entity"))
    p.add_argument("name", help=t("cli.help.memory.name"))
    _library(p)
    _cid(p)
    p.set_defaults(func=_cmd_memory)

    p_facts = _add("facts", "cli.help.memory.facts")
    p_facts_sub = p_facts.add_subparsers(dest="people_command")
    p = p_facts_sub.add_parser("list", help=t("cli.help.memory.facts.list"))
    p.add_argument("--entity", default="", help=t("cli.help.memory.entity"))
    _library(p)
    _cid(p)
    p.set_defaults(func=_cmd_memory)
    p = p_facts_sub.add_parser("edit", help=t("cli.help.memory.facts.edit"))
    p.add_argument("fact_id", help=t("cli.help.memory.fact_id"))
    p.add_argument("--object", default=None, help=t("cli.help.memory.object"))
    p.add_argument("--confidence", type=float, default=None, help=t("cli.help.memory.confidence"))
    p.add_argument("--status", default=None, help=t("cli.help.memory.status"))
    _library(p)
    _cid(p)
    p.set_defaults(func=_cmd_memory)
    p = p_facts_sub.add_parser("remove", help=t("cli.help.memory.facts.remove"))
    p.add_argument("fact_id", help=t("cli.help.memory.fact_id"))
    _library(p)
    _cid(p)
    p.set_defaults(func=_cmd_memory)

    for domain in ("impression", "owner", "importance", "pin-person"):
        p = _add(domain, f"cli.help.memory.{domain.replace('-', '_')}")
        p_sub = p.add_subparsers(dest="people_command")
        if domain == "impression":
            for action in ("show", "set", "clear"):
                q = p_sub.add_parser(action, help=t(f"cli.help.memory.impression.{action}"))
                q.add_argument("entity", help=t("cli.help.memory.entity"))
                if action == "set":
                    q.add_argument("text", help=t("cli.help.memory.text"))
                _library(q)
                _cid(q)
                q.set_defaults(func=_cmd_memory)
        elif domain == "owner":
            for action in ("show", "set", "clear"):
                q = p_sub.add_parser(action, help=t(f"cli.help.memory.owner.{action}"))
                if action == "set":
                    q.add_argument("entity", help=t("cli.help.memory.entity"))
                _library(q)
                _cid(q)
                q.set_defaults(func=_cmd_memory)
        elif domain == "importance":
            for action in ("show", "set"):
                q = p_sub.add_parser(action, help=t(f"cli.help.memory.importance.{action}"))
                q.add_argument("entity", help=t("cli.help.memory.entity"))
                if action == "set":
                    q.add_argument("value", type=int, help=t("cli.help.memory.value"))
                _library(q)
                _cid(q)
                q.set_defaults(func=_cmd_memory)
        else:
            for action in ("set", "clear"):
                q = p_sub.add_parser(action, help=t(f"cli.help.memory.pin_person.{action}"))
                q.add_argument("entity", help=t("cli.help.memory.entity"))
                _library(q)
                _cid(q)
                q.set_defaults(func=_cmd_memory)

    p_library = _add("library", "cli.help.memory.library_group")
    p_library_sub = p_library.add_subparsers(dest="library_command")
    p = p_library_sub.add_parser("create", help=t("cli.help.memory.library_create"))
    p.add_argument("--name", default="", help=t("cli.help.memory.library_name"))
    p.add_argument(
        "--backend",
        choices=("memory", "memory-lite"),
        default="memory-lite",
        help=t("cli.help.memory.library_backend"),
    )
    p.set_defaults(func=_cmd_memory)
    p_library_sub.add_parser("list", help=t("cli.help.memory.library_list")).set_defaults(
        func=_cmd_memory
    )
    p_library.set_defaults(func=_cmd_memory, library_command="list")

    p_notes = _add("notes", "cli.help.memory.notes")
    p_notes_sub = p_notes.add_subparsers(dest="notes_command")
    for action in ("list", "search", "show", "edit", "remove"):
        q = p_notes_sub.add_parser(action, help=t(f"cli.help.memory.notes.{action}"))
        _library(q)
        _cid(q)
        if action == "search":
            q.add_argument("query", nargs="?", default="", help=t("cli.help.memory.query"))
        elif action in ("show", "remove"):
            q.add_argument("note_id", help=t("cli.help.memory.note_id"))
        elif action == "edit":
            q.add_argument("note_id", nargs="?", default="", help=t("cli.help.memory.note_id"))
            q.add_argument("--content", default=None, help=t("cli.help.memory.text"))
        q.set_defaults(func=_cmd_memory)

    # ---- 运维
    p = _add("rebuild-vectors", "cli.help.memory.rebuild")
    _library(p)
    p.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    p.set_defaults(func=_cmd_memory)

    p = _add("convert", "cli.help.memory.convert")
    _library(p)
    p.add_argument(
        "--to", required=True, choices=("memory", "memory-lite"), help=t("cli.help.memory.to")
    )
    p.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    p.set_defaults(func=_cmd_memory)

    p = _add("cleanup-vectors", "cli.help.memory.cleanup")
    p.add_argument("--days", type=int, default=None, help=t("cli.help.memory.days"))
    p.set_defaults(func=_cmd_memory)

    p = _add("retired", "cli.help.memory.retired")
    _library(p)
    p.set_defaults(func=_cmd_memory)

    p = _add("snapshot", "cli.help.memory.snapshot")
    _library(p)
    p.add_argument("--notes", default="", help=t("cli.help.memory.notes_arg"))
    p.set_defaults(func=_cmd_memory)

    p = _add("snapshots", "cli.help.memory.snapshots")
    _library(p)
    p.set_defaults(func=_cmd_memory)

    p = _add("snapshot-restore", "cli.help.memory.snapshot_restore")
    _library(p)
    p.add_argument("package", help=t("cli.help.memory.package"))
    p.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    p.set_defaults(func=_cmd_memory)
    p_memory.set_defaults(func=_cmd_memory, memory_command=None)


def _mount_character(sub: argparse._SubParsersAction) -> None:
    """挂 `aris character` 子命令(生命周期 + 绑定)。"""
    p_character = sub.add_parser("character", help=t("cli.help.character"))
    p_sub = p_character.add_subparsers(dest="character_command")
    p_new = p_sub.add_parser("new", help=t("cli.help.character.new"))
    p_new.add_argument("--cid", default=None, help=t("cli.help.character.cid"))
    p_new.add_argument("--name", default=None, help=t("cli.help.character.name"))
    p_new.add_argument("--persona-file", default=None, help=t("cli.help.character.persona_file"))
    p_new.add_argument("--library", default="", help=t("cli.help.character.library_id"))
    p_new.add_argument("--model", default="", help=t("cli.help.character.model_ref"))
    p_new.set_defaults(func=_cmd_character)
    p_sub.add_parser("list", help=t("cli.help.character.list")).set_defaults(func=_cmd_character)
    p = p_sub.add_parser("show", help=t("cli.help.character.show"))
    p.add_argument("cid", help=t("cli.help.character.cid"))
    p.set_defaults(func=_cmd_character)
    p = p_sub.add_parser("rename", help=t("cli.help.character.rename"))
    p.add_argument("cid", help=t("cli.help.character.cid"))
    p.add_argument("name", help=t("cli.help.character.name"))
    p.set_defaults(func=_cmd_character)
    p = p_sub.add_parser("set-prompt", help=t("cli.help.character.set_prompt"))
    p.add_argument("cid", help=t("cli.help.character.cid"))
    p.add_argument("--file", default=None, help=t("cli.help.character.file"))
    p.add_argument("--text", default=None, help=t("cli.help.character.text"))
    p.set_defaults(func=_cmd_character)
    p = p_sub.add_parser("model", help=t("cli.help.character.model"))
    p.add_argument("cid", help=t("cli.help.character.cid"))
    p.add_argument("ref", nargs="?", default=None, help=t("cli.help.character.model_ref"))
    p.set_defaults(func=_cmd_character)
    p = p_sub.add_parser("library", help=t("cli.help.character.library"))
    p.add_argument("cid", help=t("cli.help.character.cid"))
    p.add_argument("library_id", nargs="?", default=None, help=t("cli.help.character.library_id"))
    p.set_defaults(func=_cmd_character)
    p = p_sub.add_parser("delete", help=t("cli.help.character.delete"))
    p.add_argument("cid", help=t("cli.help.character.cid"))
    p.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    p.set_defaults(func=_cmd_character)
    p_sub.add_parser("trash", help=t("cli.help.character.trash")).set_defaults(func=_cmd_character)
    p = p_sub.add_parser("restore", help=t("cli.help.character.restore"))
    p.add_argument("trash_name", help=t("cli.help.character.trash_name"))
    p.set_defaults(func=_cmd_character)
    p = p_sub.add_parser("purge", help=t("cli.help.character.purge"))
    p.add_argument("trash_name", help=t("cli.help.character.trash_name"))
    p.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    p.set_defaults(func=_cmd_character)
    p_character.set_defaults(func=_cmd_character)


def build_parser() -> tuple[argparse.ArgumentParser, dict[str, argparse.ArgumentParser]]:
    """构建顶层 argparse 解析器与子命令解析器表（每次调用都重新构建）。"""
    parser = argparse.ArgumentParser(prog="aris", description=t("cli.app.description"))
    parser.add_argument("--version", action="version", version=f"Aris {__version__}")
    parser.add_argument("--verbose", action="store_true", help=t("cli.help.verbose"))
    parser.add_argument(
        "--secrets-overlay",
        default=None,
        metavar="PATH",
        help=t("cli.help.secrets_overlay"),
    )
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

    p_skills = sub.add_parser("skills", help=t("cli.help.skills"))
    p_skills_sub = p_skills.add_subparsers(dest="skills_command")
    p_skills_sub.add_parser("list", help=t("cli.help.skills.list")).set_defaults(func=_cmd_skills)
    p_skills_import = p_skills_sub.add_parser("import", help=t("cli.help.skills.import"))
    p_skills_import.add_argument("zip", help=t("cli.help.skills.zip"))
    p_skills_import.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    p_skills_import.set_defaults(func=_cmd_skills)
    p_skills_delete = p_skills_sub.add_parser("delete", help=t("cli.help.skills.delete"))
    p_skills_delete.add_argument("name", help=t("cli.help.skills.name"))
    p_skills_delete.set_defaults(func=_cmd_skills)
    p_skills.set_defaults(func=_cmd_skills, skills_command="list")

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

    _mount_memory(sub)
    _mount_character(sub)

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

    p_platforms = sub.add_parser("platforms", help=t("cli.help.platforms"))
    p_platforms_sub = p_platforms.add_subparsers(dest="platforms_command")
    p_platforms_status = p_platforms_sub.add_parser("status", help=t("cli.help.platforms.status"))
    p_platforms_status.set_defaults(func=_cmd_platforms)
    p_platforms_login = p_platforms_sub.add_parser("login", help=t("cli.help.platforms.login"))
    p_platforms_login.add_argument("account_id", help=t("cli.help.platforms.account_id"))
    p_platforms_login.set_defaults(func=_cmd_platforms)
    p_platforms.set_defaults(func=_cmd_platforms, platforms_command="status")

    p_autorun = sub.add_parser("autorun", help=t("cli.help.autorun"))
    p_autorun_sub = p_autorun.add_subparsers(dest="autorun_command")
    p_ar_list = p_autorun_sub.add_parser("list", help=t("cli.help.autorun.list"))
    p_ar_list.add_argument("--cid", default="", help=t("cli.help.autorun.cid"))
    p_ar_list.add_argument(
        "--enabled", choices=("true", "false"), default=None, help=t("cli.help.autorun.enabled")
    )
    p_ar_list.set_defaults(func=_cmd_autorun)
    p_ar_add = p_autorun_sub.add_parser("add", help=t("cli.help.autorun.add"))
    p_ar_add.add_argument("cid", help=t("cli.help.autorun.cid"))
    p_ar_add.add_argument("name", help=t("cli.help.autorun.name"))
    p_ar_add.add_argument(
        "trigger_type",
        choices=("once", "interval", "cron"),
        help=t("cli.help.autorun.trigger_type"),
    )
    p_ar_add.add_argument("trigger_expr", help=t("cli.help.autorun.trigger_expr"))
    p_ar_add.add_argument("--prompt", required=True, help=t("cli.help.autorun.prompt"))
    p_ar_add.add_argument(
        "--gate",
        choices=("never", "auto", "always"),
        default="auto",
        help=t("cli.help.autorun.gate"),
    )
    p_ar_add.add_argument("--timezone", default="", help=t("cli.help.autorun.timezone"))
    p_ar_add.set_defaults(func=_cmd_autorun)
    for name in ("enable", "disable", "run", "rm"):
        p_sub = p_autorun_sub.add_parser(name, help=t(f"cli.help.autorun.{name}"))
        p_sub.add_argument("task_id", help=t("cli.help.autorun.task_id"))
        p_sub.set_defaults(func=_cmd_autorun)
    p_autorun.set_defaults(func=_cmd_autorun, autorun_command="list")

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
        "platforms": p_platforms,
        "autorun": p_autorun,
    }
    return parser, parsers
