"""character 命令域:角色的创建与管理(S10 §4.8)。

- `new`:默认交互式(名字 / cid / 人设文件 / 记忆库 / 模型),也支持全参数化;
- `list` / `show`:看角色与绑定(平台绑定由 platforms 配置现算);
- `rename` / `set-prompt`:只动名字 / 只动人设;
- `model` / `library`:改角色模型 / 记忆库绑定;
- `delete` / `trash` / `restore` / `purge`:软删除与回收站。
"""

from __future__ import annotations

import argparse
from pathlib import Path

from aris.i18n import t


def _confirm(*, yes: bool) -> bool:
    if yes:
        return True
    for _ in range(2):
        if input(t("cli.memory.confirm")).strip().lower() != "y":
            print(t("cli.memory.cancelled"))
            return False
    return True


def _cmd_character(args: argparse.Namespace) -> int:
    """角色命令域总入口。"""
    from aris.core import call
    from aris.serve import assemble

    assemble()
    action = getattr(args, "character_command", None)
    try:
        if action == "new":
            name = args.name
            if name is None:
                name = input(t("cli.character.name_prompt")).strip()
            cid = args.cid
            if cid is None:
                cid = input(t("cli.character.cid_prompt")).strip() or None
            prompt = None
            if args.persona_file:
                prompt = Path(args.persona_file).read_text("utf-8")
            created = call(
                "character.create",
                name or None,
                cid,
                prompt,
                args.library or None,
                args.model or None,
            )
            print(t("cli.character.created", cid=created["cid"], name=created["name"]))
            return 0
        if action == "list":
            roles = call("character.list") or []
            if not roles:
                print(t("cli.character.empty"))
            for role in roles:
                print(
                    f"{role['cid']:20s} {role['name']:12s} "
                    f"library={role.get('library_id') or '-':38s} model={role.get('model') or '-'}"
                )
            return 0
        if action == "show":
            roles = {role["cid"]: role for role in call("character.list") or []}
            role = roles.get(args.cid)
            if role is None:
                print(t("cli.memory.not_found"))
                return 1
            print(f"cid: {role['cid']}")
            print(f"name: {role['name']}")
            print(f"path: {role['path']}")
            print(f"library: {role.get('library_id') or '-'}")
            print(f"model: {role.get('model') or '-'}")
            platforms = ", ".join(call("character.platform_ids", role["cid"]) or []) or "-"
            print(f"platforms: {platforms}")
            prompt = call("character.system_prompt", role["cid"]) or ""
            print("prompt:")
            print(prompt or t("cli.character.prompt_empty"))
            return 0
        if action == "rename":
            result = call("character.rename", args.cid, args.name)
            print(t("cli.character.created", cid=result["cid"], name=result["name"]))
            return 0
        if action == "set-prompt":
            text = Path(args.file).read_text("utf-8") if args.file else args.text
            if text is None:
                text = input(t("cli.character.prompt_prompt"))
            call("character.set_prompt", args.cid, text)
            print(t("cli.memory.done", entry=args.cid))
            return 0
        if action == "model":
            if args.ref:
                call("character.set_model", args.cid, args.ref)
                print(t("cli.memory.done", entry=f"{args.cid} → {args.ref}"))
            else:
                print(call("character.model", args.cid) or "-")
            return 0
        if action == "library":
            if args.library_id:
                call("character.set_library", args.cid, args.library_id)
                print(t("cli.memory.done", entry=f"{args.cid} → {args.library_id}"))
            else:
                roles = {role["cid"]: role for role in call("character.list") or []}
                print((roles.get(args.cid) or {}).get("library_id") or "-")
            return 0
        if action == "delete":
            roles = {role["cid"]: role for role in call("character.list") or []}
            role = roles.get(args.cid)
            if role is None:
                print(t("cli.memory.not_found"))
                return 1
            if not _confirm(yes=args.yes):
                return 1
            print(call("character.delete", args.cid))
            return 0
        if action == "trash":
            for item in call("character.trash") or []:
                print(f"{item['name']}  cid={item['cid']}")
            return 0
        if action == "restore":
            print(call("character.restore", args.trash_name))
            return 0
        if action == "purge":
            if not _confirm(yes=args.yes):
                return 1
            print(call("character.purge", args.trash_name))
            return 0
    except Exception as exc:  # noqa: BLE001
        print(t("cli.memory.failed", error=f"{type(exc).__name__}: {exc}"))
        return 1
    print(t("cli.memory.unknown", action=action or ""))
    return 2


__all__ = ["_cmd_character"]
