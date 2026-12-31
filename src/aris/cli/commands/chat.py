""" "chat 命令域：TUI 对话（含历史别名 tui）。"""

from __future__ import annotations

import argparse

from aris.i18n import t
from aris.infra.settings import get_settings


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
