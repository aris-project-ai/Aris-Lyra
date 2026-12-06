"""MatrixAdapter：contract.Adapter 的 Matrix 实现（T2 主体）。"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from nio import AsyncClient

from ...contract import Outbound, SendResult
from ...manager import SyncFailure
from . import send as send_mod
from .auth import ensure_login
from .sync import sync_forever


class MatrixAdapter:
    """一个 Matrix 账号一个实例；sync 循环与发送都经它。"""

    def __init__(self, account: Any) -> None:
        self.account = account
        self.client = AsyncClient(account.homeserver, account.user_id)
        self._sync_task: asyncio.Task | None = None
        self._seen: set[str] = set()
        self._stop_requested = False

    async def login(self) -> None:
        """登录 / 恢复（密码或 token）；device_id 沿用策略在 auth。"""
        device_id = await ensure_login(self.client, self.account)
        from ...state import save_state

        save_state(self.account.id, {"device_id": device_id, "status": "connecting"})

    async def _run_sync(self) -> None:
        """同步主循环包装：分类异常交给 manager（经 SyncFailure）。"""
        from ...state import load_state, save_state

        state = load_state(self.account.id)
        await sync_forever(
            self.client,
            self.account,
            on_inbound=self._on_inbound,
            on_reauth=lambda: None,
            seen=self._seen,
            load_since=lambda: state.get("next_batch", ""),
            save_since=lambda token: save_state(
                self.account.id,
                {"next_batch": token, "status": "connected", "last_sync_at": int(time.time())},
            ),
            load_state=lambda: state,
        )

    def _on_inbound(self, inbound: Any) -> None:
        """适配器 → manager 注入的回调（T5 接线；当前占位打印）。"""
        if self._inbound_callback is not None:
            self._inbound_callback(inbound)

    _inbound_callback: Any = None

    def set_inbound_callback(self, callback: Any) -> None:
        """manager 注入入站回调（→ chat.submit）。"""
        self._inbound_callback = callback

    def start_sync(self) -> None:
        """在 owner 线程的 asyncio loop 上启动同步任务（manager 负责创建 loop）。"""
        self._stop_requested = False
        self._sync_task = asyncio.get_running_loop().create_task(self._sync_loop())

    async def _sync_loop(self) -> None:
        """同步循环 + 永不退出的退避重连（分类上抛转内部处理）。"""
        attempts = 0
        while not self._stop_requested:
            try:
                await self.login()
                await self._run_sync()
            except SyncFailure as exc:
                if exc.category == "reauth":
                    from ...state import save_state

                    save_state(
                        self.account.id, {"status": "reauth_required", "last_error": str(exc)}
                    )
                    raise  # 需重登：不自动重试（页面提示）
                if exc.category == "fatal":
                    from ...state import save_state

                    save_state(self.account.id, {"status": "failed", "last_error": str(exc)})
                    raise  # 不可恢复：manager 决定停该账号
                attempts += 1
                delay = min(2 ** min(attempts, 8), 60 if attempts < 10 else 300)
                from ...state import save_state

                save_state(
                    self.account.id,
                    {"status": "reconnecting", "last_error": str(exc), "retry_count": attempts},
                )
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 —— 网络层异常按可重连处理
                attempts += 1
                delay = min(2 ** min(attempts, 8), 60 if attempts < 10 else 300)
                await asyncio.sleep(delay)

    def stop_sync(self, timeout_s: float = 10.0) -> None:
        """协作式停止：先请求退出，超时 cancel（T3 的停机窗口在 manager）。"""
        self._stop_requested = True
        self.client.stop_sync_forever()
        task = self._sync_task
        if task is not None and not task.done():
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline and not task.done():
                time.sleep(0.2)
            if not task.done():
                task.cancel()

    def send(self, outbound: Outbound) -> SendResult:
        """发送（在 owner loop 上调度并等待；manager 保证同房间串行）。"""
        future = asyncio.run_coroutine_threadsafe(
            send_mod.send_message(self.client, outbound), asyncio.get_event_loop()
        )
        return future.result(timeout=30)

    def report_status(self) -> dict[str, Any]:
        from ...state import load_state

        return load_state(self.account.id)
