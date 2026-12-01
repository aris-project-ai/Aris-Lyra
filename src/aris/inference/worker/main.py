"""worker 入口：跑在 worker venv 里的那个进程（S5 §3 / §5）。

**这里不能 `import aris`**：worker venv 只装了后端依赖，没有主进程的 `aris` 包
（也没有 loguru、pydantic 等）。所以本文件按「脚本」加载同目录的 `proto.py` /
`schema.py`，再把后端实现按文件路径加载进来。

启动方式（由 `worker/managed.py` 拼好命令）：

    <venv>/bin/python <src>/aris/inference/worker/main.py \
        --backend onnx_runtime --socket <runtime>/run/x.sock --model <artifact dir>

worker **不是 CMCB 模块**：不注册服务、不认识业务语义（S5 §3）。
"""

from __future__ import annotations

import argparse
import importlib.util
import socket
import sys
import threading
import traceback
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
_BACKENDS = _HERE.parent / "backends"


def _load(name: str, path: Path) -> Any:
    """按文件路径加载一个模块（worker venv 里没有 aris 包，不能用包 import）。"""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# proto / schema 是纯标准库实现，按路径加载即可
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
proto = _load("aris_proto", _HERE / "proto.py")
schema = _load("aris_schema", _HERE / "schema.py")

# 后端 → worker 侧实现的相对路径（v1 只支持两个后端）
BACKEND_IMPLS: dict[str, tuple[str, str]] = {
    "onnx_runtime": ("aris_backend_onnx", "onnx_runtime/worker_side.py"),
    "llama_cpp": ("aris_backend_llama", "llama_cpp/worker_side.py"),
    # 决策模型：xllamacpp 才提供 handle_systemone（llama-cpp-python 没有）
    "xllamacpp": ("aris_backend_xllama", "xllamacpp/worker_side.py"),
}


class WorkerServer:
    """一条 socket 上的 worker 主循环。"""

    def __init__(self, backend: str, socket_path: Path, model_dir: Path | None = None) -> None:
        self.backend = backend
        self.socket_path = socket_path
        self.model_dir = model_dir
        self._impl: Any = None
        # 后台生成线程往这里发消息；`serve()` 装配真正的写函数
        self._send: Any = None
        self._send_lock = threading.Lock()
        # req_id → 取消标记（生成线程检查它）
        self._cancels: dict[str, threading.Event] = {}

    def capabilities(self) -> dict[str, Any]:
        """当前后端的实际能力（加载后以探测结果为准，S5 §4「加载后探测校正」）。"""
        if self._impl is not None:
            caps = getattr(self._impl, "capabilities", None)
            if callable(caps):
                return dict(caps())
        return {"chat": False, "embedding": False, "decision": False}

    def hello(self) -> dict[str, Any]:
        """握手第一条：身份 + 协议版本。"""
        return {
            "type": "hello",
            "protocol": {"major": schema.PROTOCOL_MAJOR, "minor": schema.PROTOCOL_MINOR},
            "backend": self.backend,
            "backend_version": self._backend_version(),
            "python": sys.version.split()[0],
        }

    def ready(self) -> dict[str, Any]:
        """握手第二条：能力表。"""
        return {
            "type": "ready",
            "protocol": {"major": schema.PROTOCOL_MAJOR, "minor": schema.PROTOCOL_MINOR},
            "capabilities": self.capabilities(),
        }

    def _backend_version(self) -> str:
        """后端包版本（取不到就报 unknown，不伪造）。"""
        try:
            import importlib.metadata as metadata

            package = {
                "llama_cpp": "llama-cpp-python",
                "onnx_runtime": "onnxruntime",
            }.get(self.backend, self.backend)
            return metadata.version(package)
        except Exception:  # noqa: BLE001 —— 版本取不到不影响推理
            return "unknown"

    def handle(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """分派一条入站消息，返回应答列表。"""
        schema.validate_typed(message)
        kind = message["type"]
        req_id = message.get("req_id")
        replies = self._dispatch(kind, message)
        if isinstance(req_id, str) and req_id:
            for reply in replies:
                reply.setdefault("req_id", req_id)
        return replies

    def _dispatch(self, kind: str, message: dict[str, Any]) -> list[dict[str, Any]]:
        """按消息类型分派；异常一律转成带命名空间的错误消息。"""
        if kind == "ping":
            return [{"type": "pong", "ts": message.get("ts", 0.0)}]
        if kind == "shutdown":
            return []
        try:
            if kind == "load":
                return self._load_model(message)
            if kind == "unload":
                return self._unload(message)
            if kind == "embed":
                return self._embed(message)
            if kind == "chat.start":
                return self._chat(message)
            if kind == "chat.cancel":
                return self._cancel(message)
            if kind == "decision.decide":
                return self._decision(message)
        except ValueError as exc:
            return [self._error(kind, message, str(exc), "model.invalid_request")]
        except RuntimeError as exc:
            return [
                self._error(
                    kind,
                    message,
                    str(exc),
                    getattr(exc, "code", "worker.error"),
                    retryable=bool(getattr(exc, "retryable", False)),
                )
            ]
        except Exception as exc:  # noqa: BLE001 —— worker 不能因单条消息退出
            traceback.print_exc(file=sys.stderr)
            return [self._error(kind, message, f"{type(exc).__name__}: {exc}", "worker.error")]
        return []

    def _error(
        self,
        kind: str,
        message: dict[str, Any],
        detail: str,
        code: str,
        *,
        retryable: bool = False,
    ) -> dict[str, Any]:
        """把异常包成协议规定的错误消息。"""
        error_type = {
            "decision.decide": "decision.error",
            "chat.start": "chat.error",
        }.get(kind, "chat.error")
        return {
            "type": error_type,
            "req_id": str(message.get("req_id", "")),
            "code": code,
            "retryable": retryable,
            "message": detail,
        }

    def _ensure_impl(self) -> Any:
        """懒加载后端实现（首次用到时按文件路径 import）。"""
        if self._impl is not None:
            return self._impl
        entry = BACKEND_IMPLS.get(self.backend)
        if entry is None:
            raise RuntimeError(f"未知后端 {self.backend}")
        module_name, relative = entry
        path = _BACKENDS / relative
        if not path.is_file():
            raise RuntimeError(f"后端实现缺失：{path}")
        module = _load(module_name, path)
        self._impl = module.create()
        return self._impl

    def _load_model(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """加载模型：把 artifact 目录交给后端实现。"""
        impl = self._ensure_impl()
        model_path = message.get("model") or (str(self.model_dir) if self.model_dir else "")
        impl.load(str(model_path), **dict(message.get("params") or {}))
        return [
            {
                "type": "loaded",
                "model": str(model_path),
                "capabilities": self.capabilities(),
            }
        ]

    def _unload(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """卸载模型（幂等）。"""
        if self._impl is not None:
            self._impl.unload()
        return [{"type": "unloaded", "model": str(message.get("model", ""))}]

    def _embed(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """批量编码。"""
        impl = self._ensure_impl()
        texts = [str(text) for text in message.get("texts", [])]
        vectors = impl.embed(texts)
        dimension = len(vectors[0]) if vectors else int(getattr(impl, "dimension", 0) or 0)
        return [
            {
                "type": "embed.result",
                "req_id": str(message.get("req_id", "")),
                "vectors": vectors,
                "dimension": dimension,
                "usage": {"texts": len(vectors)},
            }
        ]

    def _chat(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """chat：**在后台线程里生成**，本方法立即返回。

        为什么必须另起线程：worker 的读循环是单线程，生成期间如果不返回，
        `chat.cancel` 就永远读不到——取消功能等于不存在（S5 §5「取消」）。
        """
        impl = self._ensure_impl()
        req_id = str(message.get("req_id", ""))
        cancel = threading.Event()
        self._cancels[req_id] = cancel
        messages = list(message.get("messages") or [])
        params = dict(message.get("params") or {})

        def _run() -> None:
            seq = 0
            try:
                for event in impl.chat(messages, params, cancel=cancel):
                    kind = event.get("kind")
                    if kind == "finish":
                        self._emit(
                            {
                                "type": "chat.end",
                                "req_id": req_id,
                                "finish_reason": event.get("text", "stop"),
                            }
                        )
                        return
                    self._emit(
                        {
                            "type": "chat.delta",
                            "req_id": req_id,
                            "seq": seq,
                            "kind": str(kind),
                            "text": str(event.get("text", "")),
                        }
                    )
                    seq += 1
            except RuntimeError as exc:
                self._emit(
                    {
                        "type": "chat.error",
                        "req_id": req_id,
                        "code": getattr(exc, "code", "worker.error"),
                        "retryable": bool(getattr(exc, "retryable", False)),
                        "message": str(exc),
                    }
                )
            finally:
                self._cancels.pop(req_id, None)

        threading.Thread(target=_run, name=f"chat-{req_id[:8]}", daemon=True).start()
        return []

    def _cancel(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """`chat.cancel`：置位取消标记；真正的 `chat.end(cancelled)` 由生成线程发。"""
        req_id = str(message.get("req_id", ""))
        event = self._cancels.get(req_id)
        if event is None:
            # 已经结束或不存在的请求：回一条 end，让调用方不必自己判超时
            return [
                {
                    "type": "chat.end",
                    "req_id": req_id,
                    "finish_reason": "cancelled",
                }
            ]
        event.set()
        return []

    def _emit(self, message: dict[str, Any]) -> None:
        """从后台线程发一条消息（持锁，避免与主循环交错写坏一帧）。"""
        send = self._send
        if send is None:
            return
        with self._send_lock:
            send(message)

    def _decision(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """决策：`state + questions → answers`（概率 / 分数，不生成文本）。

        决策**串行**（S5 §7）：同一时刻只判一次，不排队——调用方已有节流 / 攒批，
        超时直接失败并由调用方降级。
        """
        impl = self._ensure_impl()
        answers = impl.decide(
            message.get("state"),
            list(message.get("questions") or []),
        )
        return [
            {
                "type": "decision.result",
                "req_id": str(message.get("req_id", "")),
                "answers": answers,
                "usage": {"questions": len(answers)},
            }
        ]


def serve(server: WorkerServer) -> int:
    """接受主进程连接并服务到 shutdown / 对端关闭。"""
    path = server.socket_path
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    path.chmod(0o600)  # S5 §12：socket 0600
    listener.listen(1)
    try:
        conn, _ = listener.accept()
        with conn, conn.makefile("rb") as reader:

            def _send(message: dict[str, Any]) -> None:
                """统一的出站口：后台生成线程也走它，天然与主循环互斥。"""
                conn.sendall(proto.encode_control(message))

            server._send = _send  # 装配后台线程的写入口
            _send(server.hello())
            while True:
                try:
                    frame_type, payload = proto.read_frame(reader)
                except proto.StreamClosed:
                    return 0
                except proto.ProtoError as exc:
                    print(f"proto error: {exc}", file=sys.stderr)
                    return 1
                if frame_type is not proto.FrameType.CONTROL:
                    continue
                message = proto.decode_control(payload)
                if message.get("type") == "client.hello":
                    _send(server.ready())
                    continue
                for reply in server.handle(message):
                    _send(reply)
                if message.get("type") == "shutdown":
                    return 0
    finally:
        listener.close()
        path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    """worker 进程入口。"""
    parser = argparse.ArgumentParser(prog="aris-inference-worker")
    parser.add_argument("--backend", required=True, help="llama_cpp / onnx_runtime")
    parser.add_argument("--socket", required=True, help="Unix socket 路径")
    parser.add_argument("--model", default="", help="模型 / artifact 目录")
    args = parser.parse_args(argv)

    server = WorkerServer(
        backend=args.backend,
        socket_path=Path(args.socket),
        model_dir=Path(args.model) if args.model else None,
    )
    return serve(server)


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["BACKEND_IMPLS", "WorkerServer", "main", "serve"]
