""" "knowledge 命令域：知识库摄入与检索。"""

from __future__ import annotations

import argparse

from aris.i18n import t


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
