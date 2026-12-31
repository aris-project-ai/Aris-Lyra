"""worker 客户端：主进程侧（S5 §5）。

职责边界：**只做传输与协议**——连接、握手、请求 / 应答配对、ping 看门狗、取消。
模型加载 / 卸载 / 显存预算归 `scheduler.py`，本文件不认业务语义。

读循环独立成线程、不放进可取消分支（S5 §5「硬约束」）；请求用 `req_id` 配对，
看门狗 5 s 一次 ping、连续 3 次无 pong 判僵死。
"""

from __future__ import annotations

import contextlib
import socket
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

from loguru import logger

from . import schema
from .proto import FrameType, ProtoError, StreamClosed, decode_control, encode_control, read_frame

# 看门狗参数（S5 §5「版本协商与看门狗」）：5 s 一 ping，连续 3 次无 pong 判僵死
PING_INTERVAL_S = 5.0
PING_MISS_LIMIT = 3
# 握手超时：真 worker 冷启动要加载解释器 + 依赖，给宽一点
HANDSHAKE_TIMEOUT_S = 60.0


class WorkerError(RuntimeError):
    """worker 层错误：`code` 落在 `worker.*` 命名空间。"""

    code = "worker.error"
    retryable = True

    def __init__(self, message: str, *, code: str | None = None, retryable: bool = True) -> None:
        if code is not None:
            self.code = code
        self.retryable = retryable
        super().__init__(message)


class WorkerTimeout(WorkerError):
    """等应答超时。"""

    code = "worker.timeout"


class WorkerCrashed(WorkerError):
    """连接断开 / 进程退出 / 看门狗判僵死。"""

    code = "worker.crashed"
    retryable = True


class WorkerNotReady(WorkerError):
    """握手未完成就发请求（调用方 bug）。"""

    code = "worker.not_ready"
    retryable = False


class Handler(Protocol):
    """流式应答的消费方：`chat.delta` 这类多帧应答走它。"""

    def __call__(self, message: dict[str, Any]) -> None: ...


class WorkerClient:
    """一条 Unix socket 上的 worker 客户端（多 session 复用同一连接）。"""

    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path
        self._sock: socket.socket | None = None
        self._reader: Any = None
        self._reader_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._send_lock = threading.Lock()
        self._pending: dict[str, list[dict[str, Any]]] = {}
        self._streams: dict[str, Handler] = {}
        self._pending_lock = threading.Condition()
        self._last_pong = 0.0
        self._missed_pings = 0
        self._hello: dict[str, Any] = {}
        self._capabilities: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def connect(self, *, timeout_s: float = HANDSHAKE_TIMEOUT_S) -> dict[str, Any]:
        """连上 socket 并完成握手，返回 worker 的 capabilities。"""
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout_s)
        sock.connect(str(self.socket_path))
        self._sock = sock
        self._reader = sock.makefile("rb")
        self._stop.clear()

        try:
            hello = self._read_one()
        except StreamClosed as exc:
            self.close()
            raise WorkerCrashed(f"worker 未发 hello 就关闭：{exc}") from exc
        schema.validate_typed(hello)
        if hello["type"] != "hello":
            self.close()
            raise WorkerError(f"期望 hello，收到 {hello['type']!r}", code="proto.unexpected")
        try:
            schema.check_version(hello)
        except schema.SchemaError as exc:
            self.close()
            raise WorkerError(str(exc), code="proto.version_mismatch", retryable=False) from exc
        self._hello = dict(hello)

        self._send(
            {
                "type": "client.hello",
                "protocol": {
                    "major": schema.PROTOCOL_MAJOR,
                    "minor": schema.PROTOCOL_MINOR,
                },
            }
        )
        try:
            ready = self._read_one()
        except StreamClosed as exc:
            self.close()
            raise WorkerCrashed(f"worker 未回 ready 就关闭：{exc}") from exc
        schema.validate_typed(ready)
        if ready["type"] != "ready":
            self.close()
            raise WorkerError(f"期望 ready，收到 {ready['type']!r}", code="proto.unexpected")
        self._capabilities = dict(ready.get("capabilities") or {})
        self._last_pong = time.monotonic()
        self._missed_pings = 0
        sock.settimeout(None)
        self._reader_thread = threading.Thread(
            target=self._read_loop, name="aris-worker-reader", daemon=True
        )
        self._reader_thread.start()
        return dict(self._capabilities)

    def close(self) -> None:
        """断开连接（幂等）；读线程自行退出。"""
        self._stop.set()
        with self._pending_lock:
            self._pending_lock.notify_all()
        sock = self._sock
        self._sock = None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                sock.close()
        reader = self._reader
        self._reader = None
        if reader is not None:
            with contextlib.suppress(OSError):
                reader.close()

    def __enter__(self) -> WorkerClient:
        self.connect()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # 属性
    # ------------------------------------------------------------------

    @property
    def capabilities(self) -> dict[str, Any]:
        """握手拿到的能力表（能力一律按它分支，不按版本号猜）。"""
        return dict(self._capabilities)

    @property
    def hello(self) -> dict[str, Any]:
        """worker 报的身份（backend / backend_version / python）。"""
        return dict(self._hello)

    @property
    def connected(self) -> bool:
        """连接是否还活着。"""
        return self._sock is not None and not self._stop.is_set()

    # ------------------------------------------------------------------
    # 请求
    # ------------------------------------------------------------------

    def request(
        self,
        message: dict[str, Any],
        *,
        timeout_s: float = 30.0,
        reply_type: str | None = None,
        terminal: tuple[str, ...] = (),
        on_message: Handler | None = None,
    ) -> list[dict[str, Any]]:
        """发一条请求并等应答。

        - ``reply_type``：只收这一种类型（可选，便于断言）；
        - ``terminal``：这些类型收到即结束（流式应答用，如 ``chat.end``）；
        - ``on_message``：每收到一条就回调（流式增量消费）。

        未声明 ``terminal`` 时按「收到一条就返回」。
        """
        if not self.connected:
            raise WorkerNotReady("worker 未连接：先 connect() 或检查进程状态")
        message = self._with_req_id(message)
        schema.validate_typed(message)
        req_id = str(message["req_id"])
        stop_types = terminal or ((reply_type,) if reply_type else ())

        deadline = time.monotonic() + timeout_s
        collected: list[dict[str, Any]] = []
        with self._pending_lock:
            self._pending[req_id] = []
        try:
            self._send(message)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise WorkerTimeout(f"等 {message['type']} 应答超时（{timeout_s}s）")
                with self._pending_lock:
                    bucket = self._pending.get(req_id, [])
                    if bucket:
                        reply = bucket.pop(0)
                    else:
                        self._pending_lock.wait(min(remaining, 0.2))
                        continue
                if on_message is not None:
                    on_message(reply)
                collected.append(reply)
                if stop_types and reply.get("type") in stop_types:
                    return collected
                if not stop_types:
                    return collected
        finally:
            with self._pending_lock:
                self._pending.pop(req_id, None)

    def stream(
        self,
        message: dict[str, Any],
        *,
        timeout_s: float = 300.0,
    ) -> Iterator[dict[str, Any]]:
        """把流式应答逐条吐出来（`chat.delta` 这类）。

        用独立 pending 桶 + 生成器：调用方 `for delta in ...` 即可，不占线程。
        """
        if not self.connected:
            raise WorkerNotReady("worker 未连接：先 connect() 或检查进程状态")
        message = self._with_req_id(message)
        schema.validate_typed(message)
        req_id = str(message["req_id"])
        deadline = time.monotonic() + timeout_s
        with self._pending_lock:
            self._pending[req_id] = []
        try:
            self._send(message)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise WorkerTimeout(f"等 {message['type']} 流式应答超时（{timeout_s}s）")
                with self._pending_lock:
                    bucket = self._pending.get(req_id, [])
                    if bucket:
                        reply = bucket.pop(0)
                    else:
                        self._pending_lock.wait(min(remaining, 0.2))
                        continue
                yield reply
                if reply.get("type") in ("chat.end", "chat.error"):
                    return
        finally:
            with self._pending_lock:
                self._pending.pop(req_id, None)

    def cancel(self, req_id: str) -> None:
        """请求取消一次生成：**发出去就返回，不等回复**。

        为什么不等：worker 收到取消后不会立刻回包——真正的 `chat.end(cancelled)`
        由生成线程在下一个 token 边界发出。如果这里等回复，调用方会先卡在自己
        的取消请求上，取消反而变成了阻塞（实测踩到过）。
        """
        if not self.connected:
            return
        message = {"type": "chat.cancel", "req_id": req_id}
        schema.validate_typed(message)
        self._send(message)

    def ping(self, *, timeout_s: float = PING_INTERVAL_S) -> bool:
        """发一次 ping 并等 pong；超时返回 False（看门狗据此累计）。"""
        try:
            replies = self.request(
                {"type": "ping", "ts": time.monotonic()},
                timeout_s=timeout_s,
                reply_type="pong",
            )
        except WorkerTimeout, WorkerCrashed:
            return False
        return bool(replies)

    def check_alive(self) -> bool:
        """看门狗心跳：连续 3 次无 pong 判僵死并断开。"""
        if not self.connected:
            return False
        if self.ping():
            self._last_pong = time.monotonic()
            self._missed_pings = 0
            return True
        self._missed_pings += 1
        if self._missed_pings >= PING_MISS_LIMIT:
            logger.warning(f"worker 连续 {self._missed_pings} 次无 pong，判定僵死并断开")
            self.close()
            return False
        return True

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _with_req_id(self, message: dict[str, Any]) -> dict[str, Any]:
        """确保请求带唯一 req_id：应答靠它配对，缺了就会串台（并发 ping 尤其明显）。

        调用方显式给了就尊重它（取消 / 关联用得到），否则这里补一个。
        """
        if str(message.get("req_id", "")).strip():
            return dict(message)
        generated = dict(message)
        generated["req_id"] = f"local-{uuid.uuid4().hex}"
        return generated

    def _send(self, message: dict[str, Any]) -> None:
        """发一帧（schema 已在校验过的前提下）。sendall 保证整帧写出。"""
        sock = self._sock
        if sock is None:
            raise WorkerNotReady("worker 未连接")
        payload = encode_control(message)
        with self._send_lock:
            try:
                sock.sendall(payload)
            except OSError as exc:
                self.close()
                raise WorkerCrashed(f"发送失败：{exc}") from exc

    def _read_one(self) -> dict[str, Any]:
        """同步读一条消息（只在握手阶段用，之后交给读线程）。"""
        reader = self._reader
        if reader is None:
            raise WorkerNotReady("worker 未连接")
        frame_type, payload = read_frame(reader)
        if frame_type is not FrameType.CONTROL:
            raise WorkerError("握手阶段收到非控制帧", code="proto.unexpected")
        return decode_control(payload)

    def _read_loop(self) -> None:
        """后台读循环：把消息按 req_id 分发给等待方；异常即断开。"""
        reader = self._reader
        if reader is None:
            return
        try:
            while not self._stop.is_set():
                try:
                    frame_type, payload = read_frame(reader)
                except StreamClosed:
                    break
                if frame_type is not FrameType.CONTROL:
                    continue
                try:
                    message = decode_control(payload)
                    schema.validate_typed(message)
                except (ProtoError, schema.SchemaError) as exc:
                    logger.warning(f"worker 消息不合协议，断开：{exc}")
                    break
                req_id = str(message.get("req_id", ""))
                with self._pending_lock:
                    bucket = self._pending.get(req_id)
                    if bucket is not None:
                        bucket.append(message)
                        self._pending_lock.notify_all()
                    else:
                        # 无主消息（如 worker 主动事件）：记日志丢弃，不炸读线程
                        logger.debug(f"丢弃无主 worker 消息：{message.get('type')}")
        except OSError as exc:
            logger.debug(f"worker 读循环结束：{exc}")
        finally:
            self._stop.set()
            with self._pending_lock:
                self._pending_lock.notify_all()


def connect(socket_path: Path, *, timeout_s: float = HANDSHAKE_TIMEOUT_S) -> WorkerClient:
    """便捷函数：建客户端并握手（失败时连接已关闭，不泄漏 fd）。"""
    client = WorkerClient(socket_path)
    client.connect(timeout_s=timeout_s)
    return client


__all__ = [
    "HANDSHAKE_TIMEOUT_S",
    "PING_INTERVAL_S",
    "PING_MISS_LIMIT",
    "WorkerClient",
    "WorkerCrashed",
    "WorkerError",
    "WorkerNotReady",
    "WorkerTimeout",
    "connect",
]
