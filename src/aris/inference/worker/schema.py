"""worker 消息族 schema 校验器（S5 §5「消息族」/ §10「契约测试」）。

**同一套校验器对 mock worker 与真 worker 双跑**，防协议漂移：mock 只是实现，
不是另一套协议。schema 用纯 Python 写（不引 jsonschema），因为规则很少且要给出
日志字段表这类精确报错。

错误码命名空间（S5 §5「错误码」）：`proto.*` / `worker.*` / `runtime.*` /
`model.*` / `device.*` / `busy.*` / `decision.*` / `full_duplex.*`。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

# 协议版本：major 不同直接拒绝；minor 向后兼容（S5 §5「版本协商」）
PROTOCOL_MAJOR = 1
PROTOCOL_MINOR = 0

# 错误码命名空间：校验 `code` 时按前缀判定，未知前缀视为协议错位
ERROR_NAMESPACES: tuple[str, ...] = (
    "proto",
    "worker",
    "runtime",
    "model",
    "device",
    "busy",
    "decision",
    "full_duplex",
)


class SchemaError(ValueError):
    """消息不符合 schema：`proto.*` 一族，触发方按协议错位处理。"""

    code = "proto.malformed"


@dataclass(frozen=True, slots=True)
class Field:
    """一个字段的校验规则：名字 + 类型 + 是否必填。

    ``kind`` 只收少量基础类型（``str`` / ``int`` / ``bool`` / ``list`` /
    ``map`` / ``number`` / ``any``）——真正需要复杂结构的消息各自写
    专用校验函数，不发明 DSL。
    """

    name: str
    kind: str = "any"
    required: bool = True


@dataclass(frozen=True, slots=True)
class Message:
    """一条消息的 schema：类型名 + 字段表。"""

    type: str
    fields: tuple[Field, ...] = field(default_factory=tuple)


_KIND_CHECKS: dict[str, type | tuple[type, ...]] = {
    "str": str,
    "int": int,
    "bool": bool,
    "list": list,
    "map": dict,
    "number": (int, float),
    "any": object,
}


def _check_kind(kind: str, value: Any) -> bool:
    """类型检查：bool 是 int 的子类，``int`` 字段必须显式排除 bool。"""
    if kind == "any":
        return True
    expected = _KIND_CHECKS.get(kind)
    if expected is None:
        raise SchemaError(f"未知字段类型 {kind!r}")
    if kind in ("int", "number"):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "bool":
        return isinstance(value, bool)
    return isinstance(value, expected)


def validate(message: Mapping[str, Any], schema: Message) -> dict[str, Any]:
    """按 schema 校验一条消息，返回原消息的浅拷贝。

    未在 schema 中声明的字段**放行**：协议向后兼容靠「新增字段不报错」实现，
    真正的版本约束走 major 协商，不靠字段白名单。
    """
    if not isinstance(message, Mapping):
        raise SchemaError(f"{schema.type} 必须是 map，得到 {type(message).__name__}")
    for spec in schema.fields:
        if spec.name not in message:
            if spec.required:
                raise SchemaError(f"{schema.type} 缺少字段 {spec.name!r}")
            continue
        value = message[spec.name]
        if not _check_kind(spec.kind, value):
            raise SchemaError(
                f"{schema.type} 的 {spec.name!r} 期望 {spec.kind}，得到 {type(value).__name__}"
            )
    return dict(message)


def check_version(hello: Mapping[str, Any]) -> tuple[int, int]:
    """校验握手里的协议版本，返回 (major, minor)。

    major 不同 → `proto.version_mismatch`（不可重试，上层直接断开）。
    minor 只记录不拒绝：能力一律靠 `ready.capabilities` 分支，不靠版本号猜。
    """
    protocol = hello.get("protocol")
    if not isinstance(protocol, Mapping):
        raise SchemaError("hello 缺少 protocol map")
    try:
        major = int(protocol.get("major", -1))
        minor = int(protocol.get("minor", 0))
    except (TypeError, ValueError) as exc:
        raise SchemaError(f"hello.protocol 版本号不是整数：{exc}") from exc
    if major != PROTOCOL_MAJOR:
        raise SchemaError(
            f"协议 major 不兼容：对端 {major}，本端 {PROTOCOL_MAJOR}（proto.version_mismatch）"
        )
    return major, minor


def check_error_code(code: str) -> str:
    """校验错误码命名空间；未知前缀视为协议错位。"""
    namespace = code.partition(".")[0]
    if namespace not in ERROR_NAMESPACES:
        raise SchemaError(f"未知错误码命名空间 {namespace!r}（code={code!r}）")
    return code


# ---------------------------------------------------------------------------
# 消息族（S5 §5 的「消息族」一节，逐条对应；新增消息先加在这里再实现）
# ---------------------------------------------------------------------------

HELLO = Message(
    "hello",
    (
        Field("protocol", "map"),
        Field("backend", "str"),
        Field("backend_version", "str"),
        Field("python", "str"),
    ),
)

# worker → 主进程的 `hello` 携带身份；主进程 → worker 的握手另用 `client.hello`，
# 只带协议版本。两者共用一个名字会让「校验器双跑」失去意义（字段要求不同）。
CLIENT_HELLO = Message("client.hello", (Field("protocol", "map"),))

READY = Message(
    "ready",
    (
        Field("protocol", "map"),
        Field("capabilities", "map"),
    ),
)

PING = Message(
    "ping", (Field("ts", "number", required=False), Field("req_id", "str", required=False))
)
PONG = Message(
    "pong", (Field("ts", "number", required=False), Field("req_id", "str", required=False))
)

LOAD = Message(
    "load",
    (
        Field("model", "str"),
        Field("artifact", "str", required=False),
        Field("params", "map", required=False),
    ),
)
LOADED = Message(
    "loaded",
    (Field("model", "str"), Field("capabilities", "map", required=False)),
)
UNLOAD = Message("unload", (Field("model", "str", required=False),))
UNLOADED = Message("unloaded", (Field("model", "str", required=False),))
SHUTDOWN = Message("shutdown")

CHAT_START = Message(
    "chat.start",
    (
        Field("req_id", "str"),
        Field("session", "str", required=False),
        Field("messages", "list"),
        Field("params", "map", required=False),
    ),
)
CHAT_DELTA = Message(
    "chat.delta",
    (Field("req_id", "str"), Field("seq", "int"), Field("kind", "str"), Field("text", "str")),
)
CHAT_END = Message(
    "chat.end",
    (
        Field("req_id", "str"),
        Field("finish_reason", "str"),
        Field("usage", "map", required=False),
    ),
)
CHAT_CANCEL = Message("chat.cancel", (Field("req_id", "str"),))
CHAT_ERROR = Message(
    "chat.error",
    (Field("req_id", "str"), Field("code", "str"), Field("retryable", "bool")),
)

DECISION_DECIDE = Message(
    "decision.decide",
    (Field("req_id", "str"), Field("state", "any"), Field("questions", "list")),
)
DECISION_RESULT = Message(
    "decision.result",
    (Field("req_id", "str"), Field("answers", "list"), Field("usage", "map", required=False)),
)
DECISION_ERROR = Message(
    "decision.error",
    (Field("req_id", "str"), Field("code", "str"), Field("retryable", "bool")),
)

EMBED = Message(
    "embed",
    (Field("req_id", "str"), Field("texts", "list"), Field("params", "map", required=False)),
)
EMBED_RESULT = Message(
    "embed.result",
    (
        Field("req_id", "str"),
        Field("vectors", "list"),
        Field("dimension", "int"),
        Field("usage", "map", required=False),
    ),
)

ALL_MESSAGES: tuple[Message, ...] = (
    HELLO,
    CLIENT_HELLO,
    READY,
    PING,
    PONG,
    LOAD,
    LOADED,
    UNLOAD,
    UNLOADED,
    SHUTDOWN,
    CHAT_START,
    CHAT_DELTA,
    CHAT_END,
    CHAT_CANCEL,
    CHAT_ERROR,
    DECISION_DECIDE,
    DECISION_RESULT,
    DECISION_ERROR,
    EMBED,
    EMBED_RESULT,
)

BY_TYPE: dict[str, Message] = {message.type: message for message in ALL_MESSAGES}


def validate_typed(message: Mapping[str, Any]) -> dict[str, Any]:
    """按消息自带的 ``type`` 字段选 schema 校验；未知类型抛 :class:`SchemaError`。"""
    kind = message.get("type")
    if not isinstance(kind, str) or not kind:
        raise SchemaError("消息缺少 type 字段")
    schema = BY_TYPE.get(kind)
    if schema is None:
        raise SchemaError(f"未知消息类型 {kind!r}（proto.unknown_message）")
    return validate(message, schema)


__all__ = [
    "ALL_MESSAGES",
    "BY_TYPE",
    "CHAT_CANCEL",
    "CHAT_DELTA",
    "CHAT_END",
    "CHAT_ERROR",
    "CHAT_START",
    "CLIENT_HELLO",
    "DECISION_DECIDE",
    "DECISION_ERROR",
    "DECISION_RESULT",
    "EMBED",
    "EMBED_RESULT",
    "ERROR_NAMESPACES",
    "HELLO",
    "LOAD",
    "LOADED",
    "PING",
    "PONG",
    "PROTOCOL_MAJOR",
    "PROTOCOL_MINOR",
    "READY",
    "SHUTDOWN",
    "UNLOAD",
    "UNLOADED",
    "Field",
    "Message",
    "SchemaError",
    "check_error_code",
    "check_version",
    "validate",
    "validate_typed",
]
