"""mock worker：纯 Python 实现对端，CI 全链路用它（S5 §10「mock 优先」）。

两条使用方式：

- :class:`MockWorker`：进程内对象，测试直接调 `handle()`，不起 socket；
- :func:`serve_socket`：把同一个 mock 挂到 Unix socket 上，主进程客户端可端到端跑。

**它不是另一套协议**：收到什么就按 `schema.py` 校验、回什么也按 `schema.py` 校验，
与真 worker 跑同一套校验器（S5 §10「契约测试」）。
"""

from __future__ import annotations

import contextlib
import socket
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from loguru import logger

from . import schema
from .proto import FrameTooLarge, FrameType, ProtoError, StreamClosed, decode_control, read_frame

# mock 的固定身份：与真 worker 的 hello 结构一致，方便同一套断言
MOCK_BACKEND = "mock"
MOCK_BACKEND_VERSION = "1.0.0"
MOCK_CAPABILITIES: dict[str, Any] = {
    "chat": True,
    "embedding": True,
    "decision": True,
    "tools": False,
    "stream": True,
    "max_sessions": 1,
}


class MockWorker:
    """无状态的假 worker：每条消息就地产生应答（需要多轮的用生成器）。"""

    def __init__(self, *, dimension: int = 8) -> None:
        self.dimension = dimension
        self.loaded: str | None = None
        self.received: list[dict[str, Any]] = []

    @property
    def capabilities(self) -> dict[str, Any]:
        """当前能力表（未加载时也一样，真 worker 也是这样）。"""
        return dict(MOCK_CAPABILITIES)

    def hello(self) -> dict[str, Any]:
        """worker → 主进程的第一条消息。"""
        return {
            "type": "hello",
            "protocol": {"major": schema.PROTOCOL_MAJOR, "minor": schema.PROTOCOL_MINOR},
            "backend": MOCK_BACKEND,
            "backend_version": MOCK_BACKEND_VERSION,
            "python": "mock",
        }

    def ready(self) -> dict[str, Any]:
        """主进程 hello 之后，worker 回报能力。"""
        return {
            "type": "ready",
            "protocol": {"major": schema.PROTOCOL_MAJOR, "minor": schema.PROTOCOL_MINOR},
            "capabilities": self.capabilities,
        }

    def handle(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """处理一条入站消息，返回要发出的消息列表（可能为空）。"""
        schema.validate_typed(message)
        self.received.append(message)
        req_id = message.get("req_id")
        replies = self._dispatch(message)
        # 协议约定：带 req_id 的请求，应答必须回同一个 req_id（客户端靠它配对）。
        if isinstance(req_id, str) and req_id:
            for reply in replies:
                reply.setdefault("req_id", req_id)
        return replies

    def _dispatch(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """按类型分派（req_id 回填由 :meth:`handle` 统一做）。"""
        kind = message["type"]

        if kind == "ping":
            return [{"type": "pong", "ts": message.get("ts", 0.0)}]
        if kind == "shutdown":
            return []
        if kind == "load":
            self.loaded = str(message["model"])
            return [
                {
                    "type": "loaded",
                    "model": self.loaded,
                    "capabilities": self.capabilities,
                }
            ]
        if kind == "unload":
            self.loaded = None
            return [{"type": "unloaded", "model": message.get("model", "")}]
        if kind == "chat.start":
            return self._chat(message)
        if kind == "embed":
            return self._embed(message)
        if kind == "decision.decide":
            return self._decide(message)
        if kind == "chat.cancel":
            return [
                {
                    "type": "chat.end",
                    "req_id": str(message["req_id"]),
                    "finish_reason": "cancelled",
                }
            ]
        return []

    def _chat(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """把最后一条 user 文本回显成三段 delta + 一条 end。"""
        req_id = str(message["req_id"])
        messages = message.get("messages") or []
        text = ""
        if messages and isinstance(messages[-1], dict):
            text = str(messages[-1].get("content", ""))
        chunks = [text[i : i + 4] for i in range(0, len(text), 4)] or [""]
        out: list[dict[str, Any]] = []
        for seq, chunk in enumerate(chunks):
            out.append(
                {
                    "type": "chat.delta",
                    "req_id": req_id,
                    "seq": seq,
                    "kind": "content",
                    "text": chunk,
                }
            )
        out.append(
            {
                "type": "chat.end",
                "req_id": req_id,
                "finish_reason": "stop",
                "usage": {"prompt_tokens": len(messages), "completion_tokens": len(chunks)},
            }
        )
        return out

    def _embed(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """确定性的假向量：同文本同向量，便于断言「同文本同向量」。"""
        texts = message.get("texts") or []
        vectors = [self._fake_vector(str(text)) for text in texts]
        return [
            {
                "type": "embed.result",
                "req_id": str(message["req_id"]),
                "vectors": vectors,
                "dimension": self.dimension,
            }
        ]

    def _fake_vector(self, text: str) -> list[float]:
        """按字符码位算一个稳定的假向量（不依赖 hash 随机化）。"""
        seed = [ord(ch) for ch in text] or [0]
        return [((seed[i % len(seed)] % 97) / 97.0) for i in range(self.dimension)]

    def _decide(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """决策：每个问题回一组归一化概率（真 worker 的口径一致）。"""
        questions = message.get("questions") or []
        answers: list[dict[str, Any]] = []
        for index, question in enumerate(questions):
            options = []
            if isinstance(question, dict):
                options = list(question.get("options") or [])
            count = max(len(options), 1)
            probability = 1.0 / count
            answers.append(
                {
                    "index": index,
                    "type": (question or {}).get("type", "binary") if question else "binary",
                    "probabilities": [probability] * count,
                    "confidence": probability,
                }
            )
        return [
            {
                "type": "decision.result",
                "req_id": str(message["req_id"]),
                "answers": answers,
                "usage": {"questions": len(questions)},
            }
        ]


def _serve_connection(conn: socket.socket, worker: MockWorker) -> None:
    """一条连接上的读循环：握手 → 直到对端关闭或协议错。"""
    with conn, conn.makefile("rb") as reader:
        try:
            conn.sendall(
                # 第一条先发 hello，等主进程回 hello 后再发 ready（与真 worker 同序）
                _pack(worker.hello())
            )
            while True:
                frame_type, payload = read_frame(reader)
                if frame_type is not FrameType.CONTROL:
                    continue  # mock 不处理音频帧
                message = decode_control(payload)
                schema.validate_typed(message)
                if message["type"] == "client.hello":
                    conn.sendall(_pack(worker.ready()))
                    continue
                for reply in worker.handle(message):
                    conn.sendall(_pack(reply))
                if message["type"] == "shutdown":
                    return
        except StreamClosed, FrameTooLarge, ProtoError, OSError:
            return
        except schema.SchemaError as exc:
            logger.warning(f"mock worker 收到不合协议的消息：{exc}")
            return


def _pack(message: dict[str, Any]) -> bytes:
    """统一出口：所有出站消息先过 schema 再编码（双跑的关键）。"""
    schema.validate_typed(message)
    from .proto import encode_control

    return encode_control(message)


def serve_socket(path: Path, *, dimension: int = 8) -> Callable[[], None]:
    """在 Unix socket 上跑 mock worker，返回停止函数（测试用）。

    socket 文件按安全边界置 0600（S5 §12「权限边界」）。
    """
    worker = MockWorker(dimension=dimension)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    path.chmod(0o600)
    server.listen(4)
    stop = threading.Event()

    def _loop() -> None:
        server.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(target=_serve_connection, args=(conn, worker), daemon=True).start()
        server.close()

    threading.Thread(target=_loop, name="aris-mock-worker", daemon=True).start()

    def _stop() -> None:
        stop.set()
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)

    return _stop


def iter_messages(
    worker: MockWorker, requests: Iterator[dict[str, Any]]
) -> Iterator[dict[str, Any]]:
    """进程内批量回放（测试用）：给一串请求，吐它们产生的应答。"""
    for request in requests:
        yield from worker.handle(request)


__all__ = [
    "MOCK_BACKEND",
    "MOCK_BACKEND_VERSION",
    "MOCK_CAPABILITIES",
    "MockWorker",
    "iter_messages",
    "serve_socket",
]
