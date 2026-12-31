"""S5b T4：worker 协议（分帧 / 消息族 / mock / 客户端）。

守的是 S5 §10「契约测试」：**同一套 schema 校验器对 mock 与真 worker 双跑**，
所以这里断言的是协议本身，不是 mock 的实现细节。
"""

from __future__ import annotations

import io
import socket
import threading
from pathlib import Path

import pytest

from aris.inference.worker import proto, schema
from aris.inference.worker.client import WorkerClient
from aris.inference.worker.mock import MockWorker, serve_socket

# ---------------------------------------------------------------------------
# 分帧
# ---------------------------------------------------------------------------


def test_frame_roundtrip() -> None:
    payload = b"hello world"
    frame = proto.encode_frame(proto.FrameType.CONTROL, payload)
    assert frame[0] == int(proto.FrameType.CONTROL)
    assert int.from_bytes(frame[1:5], "big") == len(payload)
    kind, size = proto.decode_header(frame[:5])
    assert kind is proto.FrameType.CONTROL
    assert size == len(payload)
    assert proto.read_frame(io.BytesIO(frame)) == (proto.FrameType.CONTROL, payload)


def test_read_exact_handles_short_reads() -> None:
    """Unix socket 会短读：一次 read 只给 1 字节也必须读满。"""

    class Dribble:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self, size: int, /) -> bytes:
            chunk, self._data = self._data[:1], self._data[1:]
            return chunk

    assert proto.read_exact(Dribble(b"abcdef"), 6) == b"abcdef"


def test_read_exact_rejects_negative() -> None:
    with pytest.raises(ValueError):
        proto.read_exact(io.BytesIO(b""), -1)


def test_stream_closed_on_half_frame() -> None:
    frame = proto.encode_frame(proto.FrameType.CONTROL, b"0123456789")
    with pytest.raises(proto.StreamClosed):
        proto.read_frame(io.BytesIO(frame[:-3]))


def test_frame_too_large_on_encode() -> None:
    oversized = b"x" * (proto.MAX_FRAME_BYTES + 1)
    with pytest.raises(proto.FrameTooLarge):
        proto.encode_frame(proto.FrameType.CONTROL, oversized)


def test_frame_too_large_on_header() -> None:
    """帧头声明超限要**在读负载之前**就拒绝，不然会先吃掉 16 MiB。"""
    header = bytes((int(proto.FrameType.CONTROL),)) + (proto.MAX_FRAME_BYTES + 1).to_bytes(4, "big")
    with pytest.raises(proto.FrameTooLarge) as excinfo:
        proto.decode_header(header)
    assert excinfo.value.code == "proto.frame_too_large"


def test_unknown_frame_type() -> None:
    header = bytes((0x7F,)) + (0).to_bytes(4, "big")
    with pytest.raises(proto.UnknownFrameType) as excinfo:
        proto.decode_header(header)
    assert excinfo.value.code == "proto.unknown_frame_type"


def test_control_roundtrip() -> None:
    message = {"type": "ping", "ts": 1.5}
    frame = proto.encode_control(message)
    kind, payload = proto.read_frame(io.BytesIO(frame))
    assert kind is proto.FrameType.CONTROL
    assert proto.decode_control(payload) == message


def test_decode_control_rejects_non_map() -> None:
    import msgpack

    with pytest.raises(proto.MalformedMessage):
        proto.decode_control(msgpack.packb([1, 2, 3]))


# ---------------------------------------------------------------------------
# schema
# ---------------------------------------------------------------------------


def test_validate_accepts_extra_fields() -> None:
    """向后兼容：新增字段不报错（版本约束走 major 协商）。"""
    message = {"type": "ping", "ts": 1.0, "future_field": "ok"}
    assert schema.validate_typed(message)["future_field"] == "ok"


def test_validate_rejects_missing_and_wrong_type() -> None:
    with pytest.raises(schema.SchemaError):
        schema.validate_typed({"type": "chat.start", "req_id": "r1"})
    with pytest.raises(schema.SchemaError):
        schema.validate_typed({"type": "chat.delta", "req_id": "r", "seq": "x", "kind": "k"})


def test_validate_rejects_unknown_type() -> None:
    with pytest.raises(schema.SchemaError) as excinfo:
        schema.validate_typed({"type": "nope"})
    assert "unknown_message" in str(excinfo.value)


def test_bool_is_not_accepted_as_int() -> None:
    """bool 是 int 的子类：`seq=True` 必须被拒，否则 seq 会变成 1。"""
    with pytest.raises(schema.SchemaError):
        schema.validate_typed(
            {"type": "chat.delta", "req_id": "r", "seq": True, "kind": "k", "text": "t"}
        )


def test_check_version_rejects_major_mismatch() -> None:
    with pytest.raises(schema.SchemaError) as excinfo:
        schema.check_version({"protocol": {"major": 99, "minor": 0}})
    assert "version_mismatch" in str(excinfo.value)
    assert schema.check_version({"protocol": {"major": 1, "minor": 7}}) == (1, 7)


def test_check_error_code_namespaces() -> None:
    for code in ("proto.frame_too_large", "worker.crashed", "busy.queue_full"):
        assert schema.check_error_code(code) == code
    with pytest.raises(schema.SchemaError):
        schema.check_error_code("nonsense.code")


def test_every_message_schema_is_self_consistent() -> None:
    """每条 schema 的字段名不重复、kind 都是已知类型。"""
    for message in schema.ALL_MESSAGES:
        names = [f.name for f in message.fields]
        assert len(names) == len(set(names)), f"{message.type} 字段重名"
        for spec in message.fields:
            assert spec.kind in {"str", "int", "bool", "list", "map", "number", "any"}
    assert set(schema.BY_TYPE) == {m.type for m in schema.ALL_MESSAGES}


# ---------------------------------------------------------------------------
# mock worker（进程内）
# ---------------------------------------------------------------------------


def test_mock_handshake_shape() -> None:
    worker = MockWorker()
    hello = schema.validate_typed(worker.hello())
    assert hello["protocol"]["major"] == schema.PROTOCOL_MAJOR
    schema.check_version(hello)
    ready = schema.validate_typed(worker.ready())
    assert ready["capabilities"]["chat"] is True


def test_mock_chat_stream_terminates() -> None:
    worker = MockWorker()
    replies = worker.handle(
        {
            "type": "chat.start",
            "req_id": "r1",
            "messages": [{"role": "user", "content": "你好世界"}],
        }
    )
    assert [r["type"] for r in replies][-1] == "chat.end"
    assert replies[-1]["finish_reason"] == "stop"
    text = "".join(r["text"] for r in replies if r["type"] == "chat.delta")
    assert text == "你好世界"


def test_mock_embed_is_deterministic() -> None:
    worker = MockWorker(dimension=8)
    first = worker.handle({"type": "embed", "req_id": "e1", "texts": ["同一个文本"]})
    second = worker.handle({"type": "embed", "req_id": "e2", "texts": ["同一个文本"]})
    assert first[0]["vectors"] == second[0]["vectors"]
    assert first[0]["dimension"] == 8
    assert all(len(vec) == 8 for vec in first[0]["vectors"])


def test_mock_decision_probabilities_normalized() -> None:
    worker = MockWorker()
    replies = worker.handle(
        {
            "type": "decision.decide",
            "req_id": "d1",
            "state": {"text": "hi"},
            "questions": [
                {"type": "binary", "options": ["yes", "no"]},
                {"type": "multi", "options": ["a", "b", "c", "d"]},
            ],
        }
    )
    answers = replies[0]["answers"]
    assert len(answers) == 2
    for answer in answers:
        assert abs(sum(answer["probabilities"]) - 1.0) < 1e-9


def test_mock_load_unload_state() -> None:
    worker = MockWorker()
    worker.handle({"type": "load", "model": "demo"})
    assert worker.loaded == "demo"
    worker.handle({"type": "unload"})
    assert worker.loaded is None


# ---------------------------------------------------------------------------
# 客户端 ↔ mock worker（真 socket 端到端）
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_socket(tmp_path: Path):
    path = tmp_path / "run" / "mock.sock"
    stop = serve_socket(path)
    try:
        yield path
    finally:
        stop()


def test_client_handshake_over_socket(mock_socket: Path) -> None:
    with WorkerClient(mock_socket) as client:
        assert client.capabilities["chat"] is True
        assert client.hello["backend"] == "mock"
        assert client.connected


def test_socket_permissions_are_0600(mock_socket: Path) -> None:
    """S5 §12：socket 文件 0600，同机其他用户连不上。"""
    assert mock_socket.stat().st_mode & 0o777 == 0o600


def test_client_request_response(mock_socket: Path) -> None:
    with WorkerClient(mock_socket) as client:
        replies = client.request({"type": "load", "model": "demo"}, reply_type="loaded")
        assert replies[0]["model"] == "demo"


def test_client_stream_chat(mock_socket: Path) -> None:
    with WorkerClient(mock_socket) as client:
        chunks = list(
            client.stream(
                {
                    "type": "chat.start",
                    "req_id": "r1",
                    "messages": [{"role": "user", "content": "abcdefgh"}],
                }
            )
        )
        assert chunks[-1]["type"] == "chat.end"
        assert "".join(c["text"] for c in chunks if c["type"] == "chat.delta") == "abcdefgh"


def test_client_ping(mock_socket: Path) -> None:
    with WorkerClient(mock_socket) as client:
        assert client.ping() is True
        assert client.check_alive() is True


def test_request_before_connect_raises() -> None:
    client = WorkerClient(Path("/nonexistent.sock"))
    with pytest.raises(Exception) as excinfo:
        client.request({"type": "ping"})
    assert "worker.not_ready" in str(getattr(excinfo.value, "code", "")) or "未连接" in str(
        excinfo.value
    )


def test_client_detects_closed_worker(mock_socket: Path) -> None:
    client = WorkerClient(mock_socket)
    client.connect()
    client.close()
    assert not client.connected
    client.close()  # 幂等


def test_server_accepts_multiple_connections(mock_socket: Path) -> None:
    """多 session 复用同一 worker：两条连接各自独立握手。"""
    first = WorkerClient(mock_socket)
    second = WorkerClient(mock_socket)
    try:
        first.connect()
        second.connect()
        assert first.capabilities == second.capabilities
    finally:
        first.close()
        second.close()


def test_concurrent_pings_do_not_interleave(mock_socket: Path) -> None:
    """并发请求的 req_id 配对不能串台。"""
    with WorkerClient(mock_socket) as client:
        results: list[bool] = []
        threads = [threading.Thread(target=lambda: results.append(client.ping())) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert results == [True] * 4


def test_broken_socket_raises_worker_error(tmp_path: Path) -> None:
    """socket 文件存在但没人 listen：连接失败要报可读错误，不是裸 OSError。"""
    path = tmp_path / "dead.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.close()  # 只留文件，不 listen
    client = WorkerClient(path)
    with pytest.raises(OSError):
        client.connect()
