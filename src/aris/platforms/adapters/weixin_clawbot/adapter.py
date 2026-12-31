"""微信 ClawBot 适配器：把 iLink 长轮询接入 platforms 的 owner loop。

仅支持个人微信单聊文本收发与语音云端转写文本；媒体 / AES / typing / 引用不实现。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from loguru import logger

from aris.infra.settings import secret

from ...aliases import RuntimeChat
from ...config import PlatformAccount
from ...contract import ChatRef, Inbound, Outbound, SendResult
from ...state import load_state, save_state
from .client import (
    DEFAULT_BASE_URL,
    STALE_TOKEN_PAUSE_S,
    StaleTokenPaused,
    WeixinClawbotClient,
    WeixinClawbotUnavailable,
)

STATE_TYPE = "weixin_clawbot"
BACKOFF_MIN_S = 2.0
BACKOFF_MAX_S = 30.0
_ITEM_PLACEHOLDER = {2: "[图片]", 4: "[文件]", 5: "[视频]"}


def message_text(item_list: Any) -> str:
    """把 item_list 归一成纯文本；未知类型转占位，不静默吞消息。"""
    parts: list[str] = []
    for item in item_list or []:
        if not isinstance(item, dict):
            parts.append("[未支持的消息]")
            continue
        kind = item.get("type")
        if kind == 1:
            text = (item.get("text_item") or {}).get("text")
            if text is not None:
                parts.append(str(text))
        elif kind == 3:
            text = (item.get("voice_item") or {}).get("text")
            parts.append(str(text) if text else "[语音]")
        elif kind in _ITEM_PLACEHOLDER:
            parts.append(_ITEM_PLACEHOLDER[kind])
        else:
            parts.append("[未支持的消息]")
    return "\n".join(p for p in parts if p)


class WeixinClawbotAdapter:
    """platforms.RuntimeAdapter 实现（同步 send + owner loop 长轮询）。"""

    def __init__(self, account: PlatformAccount) -> None:
        self.account = account
        state = load_state(account.id, platform_type=STATE_TYPE)
        token = secret("platform", account.id, "bot_token") or ""
        self.client = WeixinClawbotClient(
            base_url=str(state.get("baseurl") or DEFAULT_BASE_URL),
            bot_token=token,
            get_updates_buf=str(state.get("get_updates_buf") or ""),
        )
        self.context_tokens: dict[str, str] = dict(state.get("context_tokens") or {})
        self.sender_names: dict[str, str] = dict(state.get("sender_names") or {})
        self.paused_until: float = float(state.get("paused_until") or 0)
        self._inbound_cb: Any = None
        self._rooms_cb: Any = None
        self._owner_loop: Any = None
        self._task: asyncio.Task | None = None
        self._dirty = False

    def set_inbound_callback(self, callback: Any) -> None:
        self._inbound_cb = callback

    def set_rooms_callback(self, callback: Any) -> None:
        self._rooms_cb = callback

    def bind_loop(self, loop: Any) -> None:
        self._owner_loop = loop

    async def login(self) -> None:
        """凭据由扫码登录写入 secrets/state；无 token 时标记需重扫。"""
        if not self.client.bot_token:
            self._save({"status": "reauth_required"})
            raise RuntimeError("缺少 bot_token：先执行 aris platforms login <账号 id>")
        self._save({"status": "connecting"})

    def start_sync(self, loop: Any) -> None:
        """在 owner loop 上启动长轮询（主线程调用须跨线程安全唤醒 loop）。"""
        self._owner_loop = loop
        asyncio.run_coroutine_threadsafe(self._launch_run(), loop)

    async def _launch_run(self) -> None:
        """在 owner loop 内记下当前 task，供 stop_sync 取消。"""
        self._task = asyncio.current_task()
        await self._run()

    def stop_sync(self, timeout_s: float = 10.0) -> None:
        task = self._task
        if task is not None and not task.done():
            loop = self._owner_loop
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(task.cancel)
            else:
                task.cancel()
        self._save({"status": "stopped"})

    def _save(self, patch: dict[str, Any]) -> None:
        save_state(self.account.id, patch, platform_type=STATE_TYPE)

    def _flush_state(self, *, status: str | None = None) -> None:
        patch: dict[str, Any] = {
            "get_updates_buf": self.client.get_updates_buf,
            "context_tokens": self.context_tokens,
            "sender_names": self.sender_names,
            "paused_until": self.paused_until,
            "last_sync_at": time.time(),
        }
        if status:
            patch["status"] = status
        self._save(patch)
        self._dirty = False

    async def _run(self) -> None:
        """长轮询主循环（单账号异常不波及其它账号）。"""
        backoff = BACKOFF_MIN_S
        while True:
            now = time.time()
            if now < self.paused_until:
                if self._dirty:
                    self._flush_state(status="paused")
                await asyncio.sleep(min(self.paused_until - now, 60.0))
                continue
            try:
                data = await self.client.get_updates()
            except StaleTokenPaused:
                # 官方 -14：暂停约 1 小时并保留凭据（不清 token）
                self.paused_until = time.time() + STALE_TOKEN_PAUSE_S
                self._flush_state(status="paused")
                logger.warning(f"[{self.account.id}] -14 暂停 1 小时，保留凭据")
                continue
            except WeixinClawbotUnavailable as exc:
                self._save({"status": "reconnecting", "last_error": str(exc)})
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX_S)
                continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 —— 单条协议异常不崩同步循环
                logger.warning(f"[{self.account.id}] getupdates 异常：{exc}")
                self._save({"status": "reconnecting", "last_error": str(exc)})
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX_S)
                continue
            backoff = BACKOFF_MIN_S
            self._handle_messages(data.get("msgs") or [])
            self._flush_state(status="connected")

    def _handle_messages(self, msgs: list[Any]) -> None:
        for msg in msgs:
            if not isinstance(msg, dict):
                continue
            try:
                self._handle_one(msg)
            except Exception as exc:  # noqa: BLE001 —— 单条异常不崩整批
                logger.warning(f"[{self.account.id}] 单条入站解析失败：{exc}")

    def _handle_one(self, msg: dict[str, Any]) -> None:
        chat_id = str(msg.get("from_user_id") or "")
        if not chat_id:
            return
        context_token = str(msg.get("context_token") or "")
        if context_token:
            self.context_tokens[chat_id] = context_token
            self._dirty = True
        sender_name = str(msg.get("sender_name") or self.sender_names.get(chat_id) or "")
        if sender_name:
            self.sender_names[chat_id] = sender_name
        event_id = str(msg.get("message_id") or msg.get("msg_id") or "")
        occurred_at = None
        ts = msg.get("create_time_ms")
        if isinstance(ts, (int, float)):
            occurred_at = float(ts) / 1000.0
        text = message_text(msg.get("item_list"))
        inbound = Inbound(
            account=self.account.id,
            chat=ChatRef(
                account=self.account.id,
                chat_id=chat_id,
                chat_type="private",
                display_name=sender_name or chat_id,
            ),
            sender=chat_id,
            sender_name=sender_name,
            text=text,
            event_id=event_id,
            occurred_at=occurred_at,
            raw=msg,
        )
        # 先登记房间快照，再投递入站：让 inbound.deliver 解析别名时簿中已有该聊天
        if self._rooms_cb is not None and context_token:
            self._rooms_cb(
                self.account.id,
                [
                    RuntimeChat(
                        account=self.account.id,
                        chat_id=chat_id,
                        chat_type="private",
                        candidates=[sender_name or chat_id],
                    )
                ],
            )
        if self._inbound_cb is not None:
            self._inbound_cb(inbound)

    def send(self, outbound: Outbound, loop: Any = None) -> SendResult:
        target_loop = loop if loop is not None else self._owner_loop
        if target_loop is None:
            return SendResult(ok=False, error="owner loop 未就绪")
        try:
            future = asyncio.run_coroutine_threadsafe(self._async_send(outbound), target_loop)
            return future.result(timeout=30)
        except TimeoutError:
            return SendResult(ok=False, error="发送超时", unknown=True)
        except Exception as exc:  # noqa: BLE001
            return SendResult(ok=False, error=str(exc))

    async def _async_send(self, outbound: Outbound) -> SendResult:
        context_token = self.context_tokens.get(outbound.chat_id, "")
        if not context_token:
            return SendResult(ok=False, error="没有有效的 context_token，无法主动推送或回复")
        try:
            data = await self.client.send_text(
                to_user_id=outbound.chat_id,
                context_token=context_token,
                text=outbound.text,
            )
        except StaleTokenPaused:
            self.paused_until = time.time() + STALE_TOKEN_PAUSE_S
            self._flush_state(status="paused")
            return SendResult(ok=False, error="凭据失效，账号暂停 1 小时")
        except WeixinClawbotUnavailable:
            return SendResult(ok=False, error="发送超时", unknown=True)
        except Exception as exc:  # noqa: BLE001
            return SendResult(ok=False, error=str(exc))
        message_id = data.get("message_id") or data.get("msg_id") or ""
        return SendResult(ok=True, event_id=str(message_id))


__all__ = ["WeixinClawbotAdapter", "message_text"]
