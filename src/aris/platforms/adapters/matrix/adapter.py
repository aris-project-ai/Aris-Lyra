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
        if self.account.e2ee:
            # v1 不实现加解密（§4.4 三条限制：无交叉签名 / 丢 store 不可解 / 已验证设备限制）；
            # fail-closed，不静默降级成明文
            raise RuntimeError(
                f"账号 {self.account.id} 启用了 E2EE，但 v1 未实现端到端加密（v1.x）；"
                "请先关闭 e2ee 或等待 v1.x"
            )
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
            on_rooms=self._on_rooms,
            seen=self._seen,
            load_since=lambda: state.get("next_batch", ""),
            save_since=lambda token: save_state(
                self.account.id,
                {"next_batch": token, "status": "connected", "last_sync_at": int(time.time())},
            ),
            load_state=lambda: state,
            save_state=lambda patch: save_state(self.account.id, patch),
        )

    def _on_inbound(self, inbound: Any) -> None:
        """同步循环 → manager 注入的入站回调（→ 白名单 → 门控 → chat.submit）。"""
        if self._inbound_callback is not None:
            self._inbound_callback(inbound)

    _inbound_callback: Any = None

    def set_inbound_callback(self, callback: Any) -> None:
        """manager 注入入站回调（→ chat.submit）。"""
        self._inbound_callback = callback

    def _on_rooms(self, chats: Any) -> None:
        """同步循环 → manager 注入的房间快照回调（带上账号 id，manager 汇总进别名簿）。"""
        if self._rooms_callback is not None:
            self._rooms_callback(self.account.id, chats)

    _rooms_callback: Any = None

    def set_rooms_callback(self, callback: Any) -> None:
        """manager 注入房间快照回调（→ 重建别名簿）。"""
        self._rooms_callback = callback

    def start_sync(self, loop: Any) -> None:
        """把同步任务提交到 owner loop（manager 持有；跨线程 create_task 安全）。"""
        self._stop_requested = False
        self._sync_task = loop.create_task(self._sync_loop())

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

    def send(self, outbound: Outbound, loop: Any = None) -> SendResult:
        """发送：把协程投到 owner loop 并等结果（nio client 只能在 owner loop 用）。

        `loop` = manager 持有的 owner loop——主线程没有运行中的 loop，
        不能用 `asyncio.get_event_loop()`；也**不能**在别的线程直接 await nio
        （会因 session 不在该 loop 报 `Not logged in`）。
        """
        target_loop = loop if loop is not None else self._owner_loop
        if target_loop is None:
            return SendResult(ok=False, error="owner loop 未就绪")
        try:
            future = asyncio.run_coroutine_threadsafe(
                send_mod.send_message(self.client, outbound), target_loop
            )
            return future.result(timeout=30)
        except TimeoutError:
            return SendResult(ok=False, error="发送超时", unknown=True)
        except Exception as exc:  # noqa: BLE001 —— 发送异常归一成 SendResult
            return SendResult(ok=False, error=str(exc))

    _owner_loop: Any = None

    def bind_loop(self, loop: Any) -> None:
        """绑定 owner loop（manager._start_one 在 start_sync 前后调用）。"""
        self._owner_loop = loop

    def report_status(self) -> dict[str, Any]:
        from ...state import load_state

        return load_state(self.account.id)
