""" "store 命令域：embedding 与存储自检。"""

from __future__ import annotations

import argparse
import sys

from aris.i18n import t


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
