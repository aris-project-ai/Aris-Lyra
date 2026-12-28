""" "store 命令域：embedding 与存储自检。"""

from __future__ import annotations

import argparse
import sys

from aris.core.bus.inference.embed import identity as bus_inference_embed_identity
from aris.core.bus.store.embed import run as bus_store_embed_run
from aris.core.bus.store.embed import status as bus_store_embed_status
from aris.i18n import t

# 自检用的编码文本：只是拿去算一条向量，不展示给用户，不走 t()
_PROBE_TEXT = "维度探针"


def _cmd_store(args: argparse.Namespace) -> int:
    """store 模块调试命令：info（模型身份 + 自检）/ embed（编码文本）。

    向量一律经总线取（`store.embed` 门面 → `inference`）：S5b 起主进程不再自己
    加载模型，这里不 import 任何 provider 实现，免得跟着 provider 退役一起坏掉。
    """
    from aris.infra.modules import module_enabled

    if not module_enabled("store"):
        print(t("cli.store.error.disabled"))
        return 1

    if args.store_command == "info":
        # identity / status 都不加载模型：没装模型、没起 worker 也能先报出
        # 「程序认为该用哪个模型、多少维」，再由自检说明能不能真算出向量。
        try:
            identity = bus_inference_embed_identity() or {}
            state = bus_store_embed_status() or {}
        except RuntimeError as e:
            print(t("cli.web.error", error=e))
            return 1
        if not identity:
            print(t("cli.store.error.inference_disabled"))
            return 1
        print(
            t(
                "cli.store.info.summary",
                model=identity.get("model") or "-",
                dim=identity.get("dimension") or "-",
                status=state.get("detail") or state.get("status") or "-",
            )
        )
        texts = [_PROBE_TEXT]
    else:
        texts = list(args.text)
        if not texts and not sys.stdin.isatty():
            texts = [line for line in sys.stdin.read().splitlines() if line.strip()]
        if not texts:
            print(t("cli.store.error.no_text"))
            return 1

    try:
        vectors = bus_store_embed_run(texts)
    except RuntimeError as e:
        # store / inference 两边的 EmbeddingError 都继承 RuntimeError
        print(t("cli.web.error", error=e))
        return 1

    if args.store_command == "info":
        print(t("cli.store.info.ok", dim=len(vectors[0])))
        return 0

    for text, vec in zip(texts, vectors, strict=True):
        preview = ", ".join(f"{v:+.4f}" for v in vec[:5])
        print(t("cli.store.embed.row", dim=len(vec), preview=preview, text=text[:40]))
    return 0
