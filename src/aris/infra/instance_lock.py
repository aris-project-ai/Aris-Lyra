"""单实例锁：`<data>/state/instance.lock` 的内核排他 flock（SERVE.md / 填缝车道）。

规则（AGENTS §6）：不写 pid、不删锁文件；进程退出（含 SIGKILL）自动释放，不依赖 PG 可用。
第二进程拿不到锁 → 拒绝（serve 退出 1 / reindex 拒执行）。
restart 的 execv 不设 CLOEXEC → 锁随 fd 原地延续，新进程自动持锁。
"""

from __future__ import annotations

import fcntl
from pathlib import Path

from . import paths


def lock_path() -> Path:
    """`<data>/state/instance.lock`。"""
    return paths.state_dir() / "instance.lock"


def _prune_closed() -> None:
    """清掉已被调用方 close 的句柄（fileno() 会 ValueError）。"""
    alive: list = []
    for handle in _HELD:
        try:
            handle.fileno()
            alive.append(handle)
        except ValueError, OSError:
            continue
    _HELD[:] = alive


def acquire(blocking: bool = False) -> int | None:
    """拿排他锁，返回锁 fd（保持打开 = 持锁）；被占返回 None。

    fd 不设 CLOEXEC：execv 原地重启时锁随 fd 延续。fd 由进程生命周期管理，
    不需要显式释放（SIGKILL / 正常退出内核都会释放）。
    """
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a")
    flags = fcntl.fcntl(handle.fileno(), fcntl.F_GETFD)
    fcntl.fcntl(handle.fileno(), fcntl.F_SETFD, flags & ~fcntl.FD_CLOEXEC)  # execv 后延续
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
    except BlockingIOError:
        handle.close()
        return None
    # fd 故意不关：持有即持锁（模块级引用防 GC）
    _prune_closed()
    _HELD.append(handle)
    return handle.fileno()


_HELD: list = []  # 持有的锁文件句柄（防 GC 关 fd 释放锁）


def held_handle(fd: int) -> object | None:
    """按 fd 找回持有的句柄（调用方 close 释放的兼容路径）。"""
    for handle in _HELD:
        try:
            if handle.fileno() == fd:
                return handle
        except ValueError, OSError:
            continue
    return None
