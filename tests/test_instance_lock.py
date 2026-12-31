"""S8 T5：单实例锁——双进程互斥 / SIGKILL 释放 / execv 延续。

全部走子进程验证：锁随进程存活（_HELD 防 GC），同进程内不可重复实验；
实验脚本在 tests/lock_experiments.py（命名不带 test_，不进测试收集）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HELPER = Path(__file__).parent / "lock_experiments.py"


def _run(experiment: str) -> subprocess.CompletedProcess:
    """子进程 fresh 状态跑一个锁实验。"""
    return subprocess.run(
        [sys.executable, str(HELPER), experiment],
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_two_processes_mutual_exclusion_and_sigkill() -> None:
    """持锁互斥 + SIGKILL 释放（内核语义，无清理路径）。"""
    result = _run("mutual")
    assert result.returncode == 0, result.stderr


def test_lock_fd_survives_exec() -> None:
    """锁 fd 不设 CLOEXEC：execv 替换映像后 flock 仍被新映像持有。"""
    result = _run("exec")
    assert result.returncode == 0, result.stderr
