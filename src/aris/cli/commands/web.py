""" "web 命令域：WebUI 启动与密码管理。"""

from __future__ import annotations

import argparse

from aris.i18n import t


def _web_password_set() -> int:
    """交互式设置 WebUI 密码，写入 secrets.toml 的哈希（0600）。"""
    import getpass

    from aris.webui.secrets_store import write_password_hash

    password = getpass.getpass(t("cli.web.password_prompt"))
    if not password:
        print(t("cli.web.password_empty"))
        return 1
    confirm = getpass.getpass(t("cli.web.password_confirm"))
    if password != confirm:
        print(t("cli.web.password_mismatch"))
        return 1
    path = write_password_hash(password)
    print(t("cli.web.password_written", path=path))
    print(t("cli.web.password_restart"))
    return 0


def _web_password_clear() -> int:
    """删除 WebUI 密码（退回免鉴权模式，强制回环）。"""
    from aris.webui.secrets_store import clear_password

    changed = clear_password()
    print(t("cli.web.password_cleared") if changed else t("cli.web.password_not_set"))
    return 0


def _cmd_web(args: argparse.Namespace) -> int:
    """WebUI 入口：

    - `aris web password set|clear`：管理登录密码（写 secrets.toml 哈希）；
    - 否则启动管理后台（组装走 serve.assemble()，端口探测归 webui 模块）。
    """
    action = getattr(args, "web_password_command", None)
    if action == "set":
        return _web_password_set()
    if action == "clear":
        return _web_password_clear()

    from aris.serve import assemble
    from aris.webui import start_server

    assemble()
    try:
        start_server(host=args.host, port=args.port)
    except RuntimeError as exc:  # 端口冲突等：给出可读错误而不是栈
        print(t("cli.web.error", error=exc))
        return 1
    return 0
