"""S5b T5：worker 的 chat 线程与取消（不依赖真模型）。

守的是**取消真的能生效**：生成在后台线程里跑，主循环还能收 `chat.cancel`。
如果 chat 在协议循环里同步执行，取消消息永远读不到——那是假取消。
"""

from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path

import pytest


def _load_worker_main():
    """按文件路径加载 worker/main.py（它刻意不 import aris 包）。"""
    path = Path(__file__).resolve().parents[1] / "src" / "aris" / "inference" / "worker" / "main.py"
    spec = importlib.util.spec_from_file_location("aris_worker_main_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class FakeChat:
    """假的 chat 实现：按固定节奏吐 token，并响应取消。"""

    def __init__(self) -> None:
        self.cancelled = False

    def chat(self, messages, params, *, cancel=None):
        for index in range(50):
            if cancel is not None and cancel.is_set():
                self.cancelled = True
                yield {"kind": "finish", "text": "cancelled"}
                return
            yield {"kind": "content", "text": f"t{index}"}
            time.sleep(0.01)
        yield {"kind": "finish", "text": "stop"}

    def capabilities(self):
        return {"chat": True}


@pytest.fixture
def worker(tmp_path: Path):
    module = _load_worker_main()
    server = module.WorkerServer(
        backend="llama_cpp", socket_path=tmp_path / "x.sock", model_dir=None
    )
    fake = FakeChat()
    sent: list[dict] = []
    lock = threading.Lock()

    def _send(message):
        with lock:
            sent.append(message)

    server._impl = fake
    server._send = _send
    return module, server, fake, sent


def test_chat_streams_in_background(worker) -> None:
    _module, server, _fake, sent = worker
    replies = server.handle(
        {
            "type": "chat.start",
            "req_id": "r1",
            "messages": [{"role": "user", "content": "hi"}],
        }
    )
    # 立即返回，生成在后台（否则 cancel 读不到）
    assert replies == []
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if any(m["type"] == "chat.end" for m in sent):
            break
        time.sleep(0.02)
    types = [m["type"] for m in sent]
    assert "chat.delta" in types
    assert types[-1] == "chat.end"
    deltas = [m for m in sent if m["type"] == "chat.delta"]
    assert all(m["req_id"] == "r1" for m in deltas)
    assert [m["seq"] for m in deltas] == list(range(len(deltas)))
    assert sent[-1]["finish_reason"] == "stop"


def test_cancel_stops_generation(worker) -> None:
    _module, server, fake, sent = worker
    server.handle(
        {
            "type": "chat.start",
            "req_id": "r2",
            "messages": [{"role": "user", "content": "hi"}],
        }
    )
    time.sleep(0.05)  # 让它先吐几个 token
    server.handle({"type": "chat.cancel", "req_id": "r2"})
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if any(m.get("req_id") == "r2" and m["type"] == "chat.end" for m in sent):
            break
        time.sleep(0.02)
    end = [m for m in sent if m.get("req_id") == "r2" and m["type"] == "chat.end"][-1]
    assert end["finish_reason"] == "cancelled"
    assert fake.cancelled is True
    # 没有跑满 50 个 token
    deltas = [m for m in sent if m.get("req_id") == "r2" and m["type"] == "chat.delta"]
    assert len(deltas) < 50


def test_cancel_unknown_req_is_harmless(worker) -> None:
    _module, server, _fake, _sent = worker
    replies = server.handle({"type": "chat.cancel", "req_id": "nope"})
    assert replies and replies[0]["finish_reason"] == "cancelled"


def test_backend_error_becomes_chat_error(worker) -> None:
    _module, server, _fake, sent = worker

    class Boom(FakeChat):
        def chat(self, messages, params, *, cancel=None):
            raise RuntimeError("模型炸了")
            yield  # pragma: no cover

    server._impl = Boom()
    server.handle({"type": "chat.start", "req_id": "r3", "messages": []})
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if any(m["type"] == "chat.error" for m in sent):
            break
        time.sleep(0.02)
    error = [m for m in sent if m["type"] == "chat.error"][-1]
    assert error["req_id"] == "r3"
    assert error["code"] == "worker.error"
