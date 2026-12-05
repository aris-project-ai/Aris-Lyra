"""S8 T5 锁实验脚本：由 test_instance_lock.py 以子进程执行（不作为测试收集）。"""

from __future__ import annotations

import os
import subprocess
import sys
import time

from aris.infra import instance_lock, paths

HOLDER_CODE = (
    "from aris.infra import instance_lock, paths; "
    "assert instance_lock.acquire() is not None; "
    "open(paths.state_dir() / 'held.marker', 'w').write('1'); "
    "import time; time.sleep(30)"
)

INNER_CODE = (
    "from aris.infra import instance_lock, paths; "
    "fd2 = instance_lock.acquire(); "
    "(paths.state_dir() / 'exec.result').write_text('acquired' if fd2 else 'held')"
)


def _clean_markers() -> None:
    """清陈旧标记：残留 marker 会令等待立刻通过，与 holder 形成抢锁竞态。"""
    state = paths.state_dir()
    for name in ("held.marker", "exec.marker", "exec.result"):
        path = state / name
        if path.is_file():
            path.unlink()


def _holder_child():
    """拿锁挂起的子进程（SIGKILL 目标）。"""
    return subprocess.Popen([sys.executable, "-c", "".join(HOLDER_CODE)])


def _wait_marker(name: str, holder: subprocess.Popen) -> None:
    """等子进程写出标记；期间 holder 死亡 = 持锁失败，立刻报错。"""
    marker = paths.state_dir() / name
    for _ in range(50):
        if holder.poll() is not None:
            raise AssertionError("holder 子进程提前退出（持锁失败）")
        if marker.is_file():
            return
        time.sleep(0.1)
    raise AssertionError(f"标记未出现：{marker}")


def experiment_mutual_exclusion() -> None:
    """持锁互斥 + SIGKILL 释放（内核语义，无清理路径）。"""
    _clean_markers()
    holder = _holder_child()
    _wait_marker("held.marker", holder)
    assert instance_lock.acquire() is None, "持锁期间另一进程必须被拒"
    holder.kill()
    holder.wait()
    time.sleep(0.3)
    assert instance_lock.acquire() is not None, "SIGKILL 后内核释放，可再拿"


def experiment_exec_chain() -> None:
    """锁 fd 不设 CLOEXEC：execv 替换映像后 flock 仍被新映像持有。"""
    _clean_markers()
    fd = instance_lock.acquire()
    assert fd is not None, "首进程必须拿到锁"
    import fcntl

    flags = fcntl.fcntl(fd, fcntl.F_GETFD)
    assert not (flags & fcntl.FD_CLOEXEC), "CLOEXEC 会让 execv 后锁丢失"
    marker = paths.state_dir() / "exec.marker"
    if not marker.is_file():
        marker.write_text("1")
        os.execv(sys.executable, [sys.executable, "-c", "".join(INNER_CODE)])
    raise SystemExit(3)  # 不应到达（exec 成功则不返回）


if __name__ == "__main__":
    which = sys.argv[1]
    if which == "mutual":
        experiment_mutual_exclusion()
    elif which == "exec":
        experiment_exec_chain()
