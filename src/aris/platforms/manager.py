"""账号生命周期管理（T3）：owner 线程 + 状态机 + 出站队列 + 优雅停机。

模式（照 mcp runtime）：matrix-nio 是 asyncio → **专属 owner 线程**的事件循环，
对外只给同步总线服务；每个账号一个适配器实例 + 一个维护协程（**账号级隔离**：
单账号不可恢复只停该账号，其余照常；按声明顺序启动，失败不阻塞后续）。

出站队列（§4.4）：`<data>/state/platforms/<account>/outbox.jsonl`——发送失败进队列，
带 txnId（幂等）/attempts；重连成功 FIFO 重发；**超过 3 次失败标记 failed 停发**；
发送成功才删除。入站不需要离线队列（since 续传已覆盖）。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from concurrent.futures import Future
from typing import Any

from loguru import logger

from .aliases import AliasBook, RuntimeChat, build_book, whitelist_allows
from .config import (
    PlatformAccount,
    PlatformsConfig,
    PlatformsConfigError,
    load_platforms,
    platform_label,
)
from .contract import Inbound, Outbound
from .registry import RuntimeAdapter, create_adapter
from .state import account_dir, load_state, save_state
from .tools import SendGate, build_tool_spec

MAX_SEND_ATTEMPTS = 3


class SyncFailure(Exception):
    """同步失败三分类：retryable（退避重连）/ reauth（需重登）/ fatal（停止该账号）。"""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.account_message = message


def _load_outbox(account: str) -> list[dict]:
    """读出站队列（FIFO）。"""
    path = account_dir(account) / "outbox.jsonl"
    if not path.is_file():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _save_outbox(account: str, rows: list[dict]) -> None:
    """整体重写队列（写失败只 warning）。"""
    path = account_dir(account) / "outbox.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
        path.write_text(payload + ("\n" if rows else ""), encoding="utf-8")
    except OSError as e:
        logger.warning(f"账号 {account} 出站队列写入失败：{e}")


class PlatformsManager:
    """持有全部账号的运行时；对外同步服务面（start/stop/status/send）。"""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._start_guard = threading.Lock()
        self._adapters: dict[str, RuntimeAdapter] = {}
        self._accounts: dict[str, PlatformAccount] = {}
        # 入站准入口（deliver）要用的配置与别名簿；start() 时重建
        self._config: PlatformsConfig | None = None
        self._book: AliasBook | None = None
        # 按角色（cid）分账的别名簿；_book 保留为装配期抓住的兼容视图（各 cid 的并集）
        self._books: dict[str, AliasBook] = {}
        # 各账号最近一次同步到的房间（账号 → chat_id → 运行时信息）；别名簿由它 + 配置重建
        self._runtime: dict[str, dict[str, RuntimeChat]] = {}
        # send_message 的每轮护栏（按 turn_id 自动换轮；跨轮保留 target 回溯表）
        self._gate = SendGate()
        self._cid = ""

    # ---------- owner 线程（mcp 模式） ----------

    def _ensure_started(self) -> None:
        """懒启动 owner 线程（幂等）。"""
        if self._thread is not None and self._thread.is_alive():
            return
        with self._start_guard:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._owner_thread, name="aris-platforms-owner", daemon=True
            )
            self._thread.start()
            self._ready.wait(timeout=15)

    def _owner_thread(self) -> None:
        """owner 线程入口：独占事件循环，长期 run。"""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready.set()
        try:
            loop.run_forever()
        except Exception as exc:  # noqa: BLE001 —— 线程整体坏了要有痕迹
            logger.error(f"platforms owner 线程异常退出：{exc}")
        finally:
            loop.close()

    def _submit(self, coro: Any, *, timeout: float = 30.0) -> Any:
        """协程交给 owner loop 同步等待（超时取消）。"""
        self._ensure_started()
        assert self._loop is not None
        future: Future[Any] = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout=timeout)
        except TimeoutError as exc:
            future.cancel()
            raise RuntimeError(f"platforms 操作超时（{timeout}s）") from exc

    # ---------- 服务面 ----------

    def start(self, only: list[str] | None = None) -> None:
        """启动全部启用账号（按声明顺序；单账号失败不阻塞后续——部分启动）。"""
        self._ensure_started()
        try:
            config = load_platforms()
        except PlatformsConfigError as e:
            logger.error(f"platforms.toml 非法，消息平台不启动：{e}")
            return
        self._config = config
        self._cid = next((a.cid for a in config.accounts if a.cid), "")
        # 复用 tool_specs() 在装配期抓住的 AliasBook；换新对象会让 send_message 永远拿着空簿
        if self._book is None:
            self._book = AliasBook(platform_labels=self._platform_labels(config))
        for account in config.accounts:
            if only is not None and account.id not in only:
                continue
            if not account.enabled:
                save_state(account.id, {"status": "disabled"}, platform_type=account.type)
                continue
            self._start_one(account)

    def _start_one(self, account: PlatformAccount) -> None:
        """单账号启动（失败只记 error，不阻塞后续——部分启动）。"""
        try:
            adapter = create_adapter(account)
            self._adapters[account.id] = adapter
            self._accounts[account.id] = account
            adapter.set_inbound_callback(self._on_inbound)
            adapter.set_rooms_callback(self._on_rooms)
            self._submit(adapter.login(), timeout=30)
            adapter.bind_loop(self._loop)
            adapter.start_sync(self._loop)
            logger.info(f"[{account.id}] 已启动")
        except Exception as exc:  # noqa: BLE001 —— 部分启动：失败不阻塞
            logger.error(f"[{account.id}] 启动失败（其余账号照常）：{exc}")
            save_state(
                account.id,
                {"status": "failed", "last_error": str(exc)},
                platform_type=account.type,
            )

    def stop(self) -> None:
        """优雅停机：先停入站（stop_sync_forever 等 10s）再 flush 出站队列。"""
        for account_id, adapter in self._adapters.items():
            try:
                adapter.stop_sync(timeout_s=10.0)
            except Exception as exc:  # noqa: BLE001 —— 停机不因单账号失败中断
                logger.warning(f"[{account_id}] 停止失败：{exc}")
        self._flush_outboxes()
        logger.info("消息平台已停止")

    def status(self) -> list[dict]:
        """各账号状态快照（六档状态机 + 附加信息）。"""
        out: list[dict] = []
        try:
            config = load_platforms()
        except PlatformsConfigError:
            return out
        for account in config.accounts:
            state = load_state(account.id, platform_type=account.type)
            default_status = "disabled" if not account.enabled else "connecting"
            out.append(
                {
                    "id": account.id,
                    "name": account.name or account.id,
                    "type": account.type,
                    "platform": platform_label(account),
                    "cid": account.cid,
                    "enabled": account.enabled,
                    "status": state.get("status", default_status),
                    "last_sync_at": state.get("last_sync_at"),
                    "last_error": state.get("last_error"),
                    "retry_count": state.get("retry_count", 0),
                }
            )
        return out

    def tool_specs(self) -> list[Any]:
        """本模块的 agent 工具声明（`platforms.ai_tools` 契约）。

        声明必须廉价：只构造 ToolSpec，不联库、不连平台。别名簿在 start() 后才有，
        但工具执行时机一定晚于 start，所以这里传 None 也不影响运行；
        真正解析失败会返回「别名无法解析」给模型。
        """

        if self._book is None:
            self._book = AliasBook()
        return [
            build_tool_spec(
                manager=self,
                gate=self._gate,
                book=self._book,
                account_id="",
                cid=self._cid,
            )
        ]

    def send(self, target: str, text: str, **kwargs: Any) -> dict:
        """发送一条：`target` 是别名，经别名簿解析成账号 + 房间。

        调用方已经解析过（如 send_message 工具）可以直传 `account_id` / `chat_id` 跳过解析。
        """
        account_id = str(kwargs.get("account_id", ""))
        chat_id = str(kwargs.get("chat_id", ""))
        if not account_id or not chat_id:
            entry = self._book.resolve(target) if self._book is not None else None
            if entry is None:
                return {"ok": False, "error": f"目标别名无法解析：{target}"}
            account_id, chat_id = entry.account, entry.chat_id
        return self._send_direct(account_id, chat_id, text, reply_to=kwargs.get("reply_to"))

    # ---------- 内部 ----------

    def _on_rooms(self, account_id: str, chats: list[RuntimeChat]) -> None:
        """适配器房间快照回调（owner 线程）：记下这个账号的房间，重建别名簿。"""
        self._runtime[account_id] = {chat.chat_id: chat for chat in chats}
        self._rebuild_book()

    def book_for(self, cid: str | None) -> AliasBook | None:
        """按角色取别名簿；没有 cid 时退回装配期抓住的兼容视图。"""
        if cid and cid in self._books:
            return self._books[cid]
        return self._book

    @staticmethod
    def _platform_labels(config: PlatformsConfig) -> dict[str, str]:
        """账号 id → 平台短名（Matrix / 微信 / …）。"""
        return {acc.id: platform_label(acc) for acc in config.accounts}

    def _rebuild_book(self) -> None:
        """按角色（cid）重建别名簿，并只登记白名单内的房间。

        必须**原地换表**：send_message 的 ToolSpec 在装配时抓住了这一个 AliasBook 对象，
        换成新对象会让工具继续拿着空簿。整表赋值是原子的，别的线程正在解析时读到的
        要么是旧表要么是新表，不会是半张。
        """
        if self._config is None or self._book is None:
            return
        self._book.platform_labels = self._platform_labels(self._config)
        accounts = {acc.id: acc for acc in self._config.accounts}
        cids = sorted({acc.cid for acc in self._config.accounts if acc.cid}) or [""]
        merged: dict[str, object] = {}
        for cid in cids:
            chats: list[RuntimeChat] = []
            for acc_id, rooms in self._runtime.items():
                acc = accounts.get(acc_id)
                if acc is None or (acc.cid or "") != cid:
                    continue
                chats.extend(
                    room
                    for room in rooms.values()
                    if whitelist_allows(whitelist=acc.whitelist, chat_id=room.chat_id, sender="")
                )
            fresh = build_book(
                platform_label=self._book.platform_label,
                config=self._config,
                runtime_chats=chats,
                platform_labels=self._platform_labels(self._config),
            )
            self._books[cid] = fresh
            for alias, entry in fresh.entries.items():
                merged.setdefault(alias, entry)
        self._book.entries = merged  # type: ignore[assignment]

    def _on_inbound(self, inbound: Inbound) -> None:
        """适配器入站回调（owner 线程）→ 白名单 → 门控 → chat.submit（T5）。"""
        account = self._accounts.get(inbound.account)
        if account is None:
            logger.warning(f"[{inbound.account}] 入站被丢：账号未注册")
            return
        if self._config is None or self._book is None:
            # start() 未跑成功或 platforms.toml 非法：入站无处可去，明确丢弃并记 error
            logger.error(f"[{inbound.account}] 入站被丢：平台配置未加载")
            return
        # owner 线程里同步调 chat.submit（队列内部串行；快路径只入队）
        from .inbound import deliver

        try:
            result = deliver(
                inbound=inbound,
                account=account,
                config=self._config,
                book=self.book_for(account.cid) or self._book,
            )
        except Exception as exc:  # noqa: BLE001 —— 单条入站异常不能让同步循环整条挂
            logger.exception(f"[{inbound.account}] 入站处理异常（本条丢弃）：{exc}")
            return

        if not isinstance(result, dict):
            logger.warning(f"[{inbound.account}] 入站处理返回异常类型：{type(result).__name__}")
            return
        if not result.get("accepted"):
            logger.debug(
                f"[{inbound.account}] 入站未受理：{result.get('reason')}"
                f"（{inbound.sender_name}: {inbound.text[:30]}）"
            )
        reply = result.get("reply")
        if reply:
            # 本回调在 owner 线程，而 adapter.send 会同步等 owner loop 的结果；
            # 必须换线程发，否则自锁。控制项回复罕见，单起守护线程即可。
            threading.Thread(
                target=self._reply_to_source,
                args=(inbound.account, inbound.chat.chat_id, reply),
                name="aris-platforms-control-reply",
                daemon=True,
            ).start()

    def _reply_to_source(self, account_id: str, chat_id: str, text: str) -> None:
        """把控制项直答发回来源（不进会话历史、不经模型）。"""
        result = self.send("", text, account_id=account_id, chat_id=chat_id)
        if not result.get("ok"):
            logger.warning(f"[{account_id}] 控制项回复发送失败：{result.get('error')}")

    def _send_direct(
        self, account_id: str, chat_id: str, text: str, *, reply_to: str | None = None
    ) -> dict:
        """直发一条（同房间串行由 owner loop 天然保证）。"""
        adapter = self._adapters.get(account_id)
        if adapter is None:
            return {"ok": False, "error": f"账号 {account_id} 未启动"}
        outbound = Outbound(
            account=account_id, chat_id=chat_id, text=text, reply_to_event_id=reply_to
        )
        try:
            result = adapter.send(outbound, self._loop)  # 同步等 owner loop 完成
        except RuntimeError as e:
            # 超时 = 结果未知：入 outbox 等 FIFO 重发
            self._enqueue(account_id, chat_id, text, reply_to)
            return {"ok": False, "error": str(e), "unknown": True}
        if result.ok:
            return {"ok": True, "event_id": result.event_id}
        if result.unknown:
            self._enqueue(account_id, chat_id, text, reply_to)
        return {"ok": False, "error": result.error}

    async def _noop(self) -> None:
        return None

    def _enqueue(self, account_id: str, chat_id: str, text: str, reply_to: str | None) -> None:
        """发送失败入队（txnId 幂等键）。"""
        rows = _load_outbox(account_id)
        rows.append(
            {
                "txn_id": uuid.uuid4().hex,
                "room_id": chat_id,
                "text": text,
                "content": {"msgtype": "m.text", "body": text},
                "reply_to": reply_to,
                "enqueued_at": int(time.time()),
                "attempts": 0,
            }
        )
        _save_outbox(account_id, rows)

    def _flush_outboxes(self) -> None:
        """停机前 flush 全部账号出站队列（能发就发；发不出的留下等下次）。"""
        for account_id, adapter in self._adapters.items():
            rows = _load_outbox(account_id)
            if not rows:
                continue
            kept: list[dict] = []
            for row in rows:
                if row["attempts"] >= MAX_SEND_ATTEMPTS:
                    kept.append(row)  # 已标 failed，不再自动重发
                    continue
                row["attempts"] += 1
                outbound = Outbound(
                    account=account_id,
                    chat_id=row["room_id"],
                    text=str(row.get("text") or row["content"].get("body", "")),
                    reply_to_event_id=row.get("reply_to"),
                    txn_id=row["txn_id"],
                )
                try:
                    result = adapter.send(outbound, self._loop)  # 同步等 owner loop 完成
                    if result.ok:
                        logger.info(f"[{account_id}] 出站补发成功 {row['txn_id'][:8]}")
                        continue  # 发送成功从队列删除
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[{account_id}] 出站补发失败：{exc}")
                kept.append(row)
            _save_outbox(account_id, kept)
