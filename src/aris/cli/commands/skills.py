"""skills 命令域：技能列表、zip 导入与删除。"""

from __future__ import annotations

import argparse

from aris.i18n import t


def _cmd_skills(args: argparse.Namespace) -> int:
    """技能管理：list / import / delete。"""
    from aris.behavior.skills.import_zip import SkillImportError
    from aris.serve import assemble
    from aris.service.behavior.skills import delete as bus_skills_delete
    from aris.service.behavior.skills import import_zip as bus_skills_import_zip
    from aris.service.behavior.skills import list as bus_skills_list

    assemble()
    cmd = getattr(args, "skills_command", "list")
    if cmd == "list":
        items = bus_skills_list() or []
        if not items:
            print(t("cli.skills.empty"))
            return 0
        for item in items:
            print(t("cli.skills.row", name=item["name"], desc=item.get("description", "")))
        return 0
    if cmd == "delete":
        if not bus_skills_delete(args.name):
            print(t("cli.skills.delete_failed", name=args.name))
            return 1
        print(t("cli.skills.deleted", name=args.name))
        return 0
    if cmd == "import":
        if not args.yes:
            print(t("cli.skills.import_warning"))
            answer = input(t("cli.skills.import_confirm")).strip().lower()
            if answer not in ("y", "yes"):
                print(t("cli.skills.import_cancelled"))
                return 1
        try:
            name = bus_skills_import_zip(args.zip)
        except SkillImportError as exc:
            print(t("cli.skills.import_failed", error=exc))
            return 1
        print(t("cli.skills.imported", name=name))
        return 0
    return 2
