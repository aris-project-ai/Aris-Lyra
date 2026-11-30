"""worker：受管子进程 + 分帧协议 + mock（S5 §5 / T4）。

- `proto.py`：帧编解码（`[type: u8][length: u32 BE][payload]`，单帧 16 MiB 上限）；
- `schema.py`：消息族 schema 校验器（mock 与真 worker 双跑同一套，防协议漂移）；
- `mock.py`：纯 Python mock worker（CI 全链路用它，不加载模型、不需要 GPU）；
- `client.py`：主进程侧客户端（握手 / 请求应答 / ping 看门狗）。

worker **不是 CMCB 模块**：不注册服务、不 import 业务模块（S5 §3）。
"""

from __future__ import annotations

from .client import WorkerClient, WorkerCrashed, WorkerError, WorkerNotReady, WorkerTimeout
from .mock import MockWorker
from .proto import MAX_FRAME_BYTES, FrameTooLarge, FrameType, ProtoError, StreamClosed
from .schema import PROTOCOL_MAJOR, PROTOCOL_MINOR, SchemaError

__all__ = [
    "MAX_FRAME_BYTES",
    "PROTOCOL_MAJOR",
    "PROTOCOL_MINOR",
    "FrameTooLarge",
    "FrameType",
    "MockWorker",
    "ProtoError",
    "SchemaError",
    "StreamClosed",
    "WorkerClient",
    "WorkerCrashed",
    "WorkerError",
    "WorkerNotReady",
    "WorkerTimeout",
]
