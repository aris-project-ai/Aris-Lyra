"""重启编排（S8 T3）：优雅收尾 + `os.execv` 原地替换（同 PID）。

归属：重启 = 「收尾编排 + 换个自己再启动」，是 serve 的既有职责变体；
core 是领域能力层不装编排、infra 不 import 业务，都不合适（S8-settings.md §2）。
webui 经总线 `call("system.restart")` 触发——不 import serve（守门约束）。

口径（§3.3，参考 AstrBot `core/process_restart.py`）：
- 收尾复用 serve 的步骤 teardown（`stop_db_on_exit=False`，**PG 不停**）；
- `sys.executable -m aris <原参数>`；锁 fd 不设 CLOEXEC，flock 原地延续；
- 失败给「请手动重启」日志。
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from . import ServeStep


# serve() 运行中持有的当前步骤表（重启收尾用；未运行 = None）
_active_steps: list[ServeStep] | None = None
_active_config: Any = None


def set_active_steps(steps: list[ServeStep], config: Any = None) -> None:
    """serve() 启动计划时登记，供重启收尾复用同一份步骤表。"""
    global _active_steps, _active_config
    _active_steps = steps
    _active_config = config


def restart_argv() -> list[str]:
    """重建启动参数向量：`sys.executable -m aris <原参数>`。"""
    return [sys.executable, "-m", "aris", *sys.argv[1:]]


def request_restart() -> None:
    """优雅收尾后 execv 原地替换（总线服务 `system.restart` 的实现）。

    不返回——调用进程被替换；失败时抛 OSError（webui 侧给「请手动重启」）。
    """
    from . import _teardown_steps  # 同模块私有：重启与正常退出共用同一收尾

    if _active_steps is not None:
        try:
            # PG 不停（重启幂等；stop_db_on_exit=False 即保留库进程）
            _teardown_steps(_active_steps, _active_config)
        except Exception as exc:  # noqa: BLE001 —— 收尾失败不阻止替换
            logger.warning(f"重启前收尾未完全成功（{exc}）；继续替换进程")
    else:
        logger.info("serve 计划未运行（如 `aris web`）：跳过步骤收尾，直接替换")

    argv = restart_argv()
    logger.info(f"重启：execv {' '.join(argv)}")
    # fd 不设 CLOEXEC：instance.lock 的 flock 随 fd 原地延续（infra/instance_lock.py）
    os.execv(argv[0], argv)
