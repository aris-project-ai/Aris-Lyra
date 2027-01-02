"""批间打断控制器（S11.2.5）。

输出进行中来了新封批 → 取消当前 LLM 请求、回滚未完成轮；打断只作用于 LLM 流式请求，
工具执行不打断；有 content / reasoning 输出才允许打断；每轮上限 interrupt_max_per_turn 次。
per-cid 运行期状态，不进配置（全局开关在 chat.toml）。
"""

from __future__ import annotations

import threading


class InterruptController:
    """单 cid 的打断状态机（同 MaiBot PlannerInterruptController 的四态 request 口径）。

    线程安全：seal（封批线程）调 request()，批次执行器（worker 线程）调其余方法。
    """

    def __init__(self, *, enabled: bool, max_per_turn: int) -> None:
        self._enabled = enabled
        self._max_per_turn = max(0, max_per_turn)
        self._lock = threading.Lock()
        self._flag = threading.Event()
        self._remaining = max(0, max_per_turn)  # 未经 start_turn 的首次请求也按满额计
        self._produced = False

    def start_turn(self) -> None:
        """每条 ask 开始时重置：清产出标记、恢复计数；窗口期已收到的打断请求顺延到本轮。"""
        with self._lock:
            pending = self._flag.is_set()
            self._flag.clear()
            self._produced = False
            self._remaining = self._max_per_turn
            if pending:
                self._flag.set()

    def mark_output(self) -> None:
        """本轮已产出 content / reasoning（执行器消费到首个真实增量时调用）。"""
        with self._lock:
            self._produced = True

    def request(self) -> str:
        """尝试打断当前轮；只在首次发起时消耗次数（幂等）。

        返回 request / duplicate / limit / disabled / quiet（本轮尚无输出，不允许打断）。
        """
        with self._lock:
            if not self._enabled or self._max_per_turn == 0:
                return "disabled"
            if self._flag.is_set():
                return "duplicate"
            if self._remaining == 0:
                return "limit"
            if not self._produced:
                return "quiet"
            self._remaining -= 1
            self._flag.set()
            return "request"

    def stop_requested(self) -> bool:
        """打断标记是否已置位（执行器作 should_stop 与打断判定）。"""
        return self._flag.is_set()

    def clear(self) -> None:
        """打断已生效（执行器完成回队处理后调用），避免标记残留误伤后续批次。"""
        self._flag.clear()


_controllers: dict[str, InterruptController] = {}
_registry_lock = threading.Lock()


def get_interrupt(cid: str) -> InterruptController:
    """取（或惰性创建）cid 的打断控制器（按当前 chat 配置）。"""
    with _registry_lock:
        controller = _controllers.get(cid)
        if controller is None:
            from .conf import get_chat_config

            config = get_chat_config()
            controller = InterruptController(
                enabled=config.interrupt_enabled,
                max_per_turn=config.interrupt_max_per_turn,
            )
            _controllers[cid] = controller
        return controller


def reset_interrupts() -> None:
    """清空注册表（测试用）。"""
    with _registry_lock:
        _controllers.clear()
