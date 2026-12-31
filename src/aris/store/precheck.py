"""数据库是否在跑的**零成本**预检（S5a）。

知识库这类页面在库里没起来时不应该等连接池超时（5 秒）——用户看到的是
「点一下卡五秒」。这里先看 unix socket 文件，再对 socket 做一次**极短**的连接试探
（本地 socket 连不上是微秒级，不是 TCP 的 5 秒）。

**socket 文件会残留**（PG 崩溃 / `-m immediate` 停库后文件还在），所以不能只看文件存在
就当它在跑——必须真连一下。这比建 TCP 连接便宜几个数量级。

权威探活仍是 `store.db_status` / `store.ready`（跑 `pg_ctl status` + `pg_isready`）。
"""

from __future__ import annotations

import os
import socket


def _socket_alive(path: str) -> bool:
    """对 unix socket 做一次极短的连接试探（成功即认为实例活着）。"""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(0.2)  # 本地 socket：0.2 秒足够判断「没人听」
    try:
        sock.connect(path)
        return True
    except OSError:
        return False
    finally:
        sock.close()


def likely_running() -> bool:
    """粗判便携实例是否在跑。

    - 配了外部 DSN：没有本地 socket，恒返回 True（让真实连接去判定）；
    - 便携实例：找到 socket 文件后**真连一次**，连不上说明是残留，返回 False。
    """
    if os.environ.get("ARIS_PG_DSN", "").strip():
        return True
    try:
        from .pgenv import detect, socket_port

        env = detect()
        if not env.installed or not (env.pgdata / "PG_VERSION").exists():
            return False
        port = socket_port(env.run_dir)
        if port is None:
            return False
        return _socket_alive(str(env.run_dir / f".s.PGSQL.{port}"))
    except Exception:  # noqa: BLE001 —— 预检失败按「没在跑」处理，交给正常错误路径
        return False


__all__ = ["likely_running"]
