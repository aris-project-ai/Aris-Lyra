"""worker 分帧协议（S5 §5）：`[type: u8][length: u32 BE][payload]`。

硬约束（改这里之前先读 `docs/process/v1/S5-local-inference.md` §5）：

- 一律 `read_exact`——Unix socket 会短读；
- 单帧上限 16 MiB，超限**断开连接**并记 `proto.frame_too_large`；
- 统一大端，不做自适应；
- 控制帧走 msgpack，音频帧走裸 PCM16LE，两者共用同一帧头，不写两套读取器。

读循环独立成 task、不放进可取消分支（取消会丢已读字节）——那是调用方的事，
本模块只保证「一次读一整帧」。
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import IntEnum
from typing import Any, Protocol

import msgpack

# 单帧上限：16 MiB。超过即视为对端失控或协议错位，直接断开而不是跳过。
MAX_FRAME_BYTES = 16 * 1024 * 1024

# 帧头长度：[type: u8] + [length: u32 BE]
HEADER_SIZE = 5


class FrameType(IntEnum):
    """帧类型（u8，只在帧头出现，不进 msgpack）。"""

    CONTROL = 0x01
    AUDIO = 0x02


class ProtoError(RuntimeError):
    """协议层错误基类：`code` 走 `proto.*` 命名空间，供上层统一处置。"""

    code = "proto.error"
    retryable = False

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        self.detail = detail
        super().__init__(message)


class FrameTooLarge(ProtoError):
    """单帧超过 16 MiB：按契约断开连接。"""

    code = "proto.frame_too_large"


class UnknownFrameType(ProtoError):
    """帧头里的类型不在已知集合内（协议错位，断开）。"""

    code = "proto.unknown_frame_type"


class StreamClosed(ProtoError):
    """对端关闭或读到半帧（正常退出也算；调用方据此收尾）。"""

    code = "proto.stream_closed"


class MalformedMessage(ProtoError):
    """msgpack 解不动，或解出来不是 map。"""

    code = "proto.malformed"


class _Readable(Protocol):
    """只要 ``read(n)`` 能返回至多 n 字节即可（``sock.makefile("rb")`` 满足）。"""

    def read(self, size: int, /) -> bytes: ...


def read_exact(stream: _Readable, size: int) -> bytes:
    """读满 size 字节；提前 EOF 抛 :class:`StreamClosed`。

    Unix socket 短读是常态，任何绕过这里的 ``read(n)`` 都是 bug。
    """
    if size < 0:
        raise ValueError(f"read_exact 不接受负数长度：{size}")
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            raise StreamClosed(f"对端提前关闭：还差 {remaining} 字节")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def encode_frame(frame_type: FrameType, payload: bytes) -> bytes:
    """打包一帧（大端长度）。超限直接拒绝，不发出去让对端猜。"""
    size = len(payload)
    if size > MAX_FRAME_BYTES:
        raise FrameTooLarge(f"单帧 {size} 字节超过上限 {MAX_FRAME_BYTES} 字节")
    return bytes((int(frame_type),)) + size.to_bytes(4, "big") + payload


def decode_header(header: bytes) -> tuple[FrameType, int]:
    """解帧头，返回 (类型, 负载长度)；类型未知或长度超限都直接抛。"""
    if len(header) != HEADER_SIZE:
        raise ValueError(f"帧头必须 {HEADER_SIZE} 字节，得到 {len(header)}")
    raw_type = header[0]
    try:
        frame_type = FrameType(raw_type)
    except ValueError as exc:
        raise UnknownFrameType(f"未知帧类型 0x{raw_type:02x}") from exc
    size = int.from_bytes(header[1:], "big")
    if size > MAX_FRAME_BYTES:
        raise FrameTooLarge(f"帧头声明 {size} 字节，超过上限 {MAX_FRAME_BYTES} 字节")
    return frame_type, size


def read_frame(stream: _Readable) -> tuple[FrameType, bytes]:
    """读一整帧（帧头 + 负载）；EOF 或半帧抛 :class:`StreamClosed`。"""
    frame_type, size = decode_header(read_exact(stream, HEADER_SIZE))
    return frame_type, read_exact(stream, size)


def encode_control(message: Mapping[str, Any]) -> bytes:
    """把一个控制消息编成帧（msgpack map）。"""
    try:
        payload = msgpack.packb(dict(message), use_bin_type=True)
    except (TypeError, ValueError) as exc:  # 不可序列化的对象是调用方 bug
        raise MalformedMessage(f"控制消息无法 msgpack 序列化：{exc}") from exc
    return encode_frame(FrameType.CONTROL, payload)


def decode_control(payload: bytes) -> dict[str, Any]:
    """解控制帧负载；不是 map 或解不动都抛 :class:`MalformedMessage`。"""
    try:
        raw = msgpack.unpackb(payload, raw=False, strict_map_key=False)
    except (msgpack.UnpackException, ValueError) as exc:
        raise MalformedMessage(f"控制帧无法 msgpack 解析：{exc}") from exc
    if not isinstance(raw, dict):
        raise MalformedMessage(f"控制帧必须是 map，得到 {type(raw).__name__}")
    return raw


__all__ = [
    "HEADER_SIZE",
    "MAX_FRAME_BYTES",
    "FrameTooLarge",
    "FrameType",
    "MalformedMessage",
    "ProtoError",
    "StreamClosed",
    "UnknownFrameType",
    "decode_control",
    "decode_header",
    "encode_control",
    "encode_frame",
    "read_exact",
    "read_frame",
]
