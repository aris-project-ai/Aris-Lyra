"""内容块模型 —— S6 正典 schema 的资源块。

消息的文本真值在 `Message.content`（含段头正文）；本模块只承载**资源块**（图片 / 音频 / 文件）
与未知类型兜底。块数组存 `chat_messages.blocks`（JSONB）与 JSONL，发送给模型前由 formatter
做投影（见 `docs/process/v1/S6-message-content-model.md` §8.2 定稿）。

约定：
- 块以**本地路径**为引用（相对 `<data>/`，如 `chat/media/2026/.../x.webp`），
  base64 / URL 只是投影时的临时形态；
- 未知 `type` 原样保留为 `UnknownBlock`，投影时降级占位，不抛异常；
- `ImageBlock.size` 对应 JSON 键 `bytes`（定稿草案命名，避开 Python 内建名）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class ContentBlockError(ValueError):
    """内容块构造或解析失败（字段缺失、类型非法、路径非法）。"""


@dataclass
class ImageBlock:
    """一张图片：原文件在 `<data>/` 下，块只存引用与元信息。"""

    path: str
    mime: str
    width: int
    height: int
    size: int  # 字节数；JSON 键为 `bytes`
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        """序列化为定稿 schema。"""
        return {
            "type": "image",
            "path": self.path,
            "mime": self.mime,
            "width": self.width,
            "height": self.height,
            "bytes": self.size,
            "sha256": self.sha256,
        }


@dataclass
class AudioBlock:
    """一段音频：v1 只定义存储形态，投影按模型能力降级（DeepSeek 无音频内容块）。"""

    path: str
    mime: str
    duration_ms: int

    def to_dict(self) -> dict[str, Any]:
        """序列化为定稿 schema。"""
        return {
            "type": "audio",
            "path": self.path,
            "mime": self.mime,
            "duration_ms": self.duration_ms,
        }


@dataclass
class FileBlock:
    """一个文件：v1 无生产方，仅定义扩展位（OpenAI chat 仅收 PDF，Anthropic 为 document）。"""

    path: str
    mime: str
    name: str

    def to_dict(self) -> dict[str, Any]:
        """序列化为定稿 schema。"""
        return {"type": "file", "path": self.path, "mime": self.mime, "name": self.name}


@dataclass
class UnknownBlock:
    """未知类型兜底：原样保留整块 JSON，投影时降级占位 `[不支持的内容:<type>]`。"""

    type: str
    raw: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """原样返回保留的 JSON（含原始 type 与全部字段）。"""
        return dict(self.raw)


# 正典块联合类型（未知类型由 UnknownBlock 兜底）
ContentBlock = ImageBlock | AudioBlock | FileBlock | UnknownBlock


def _require_str(data: dict[str, Any], key: str) -> str:
    """取非空字符串字段，缺失或非法即抛 `ContentBlockError`。"""
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise ContentBlockError(f"内容块缺少合法的 {key!r} 字段（非空字符串）")
    return value


def _require_mime(data: dict[str, Any]) -> str:
    """取 mime 字段，要求形如 type/subtype。"""
    mime = _require_str(data, "mime")
    if "/" not in mime:
        raise ContentBlockError(f"内容块 mime 非法（须形如 type/subtype）：{mime!r}")
    return mime


def _require_nonneg_int(data: dict[str, Any], key: str) -> int:
    """取非负整数字段（bool 不是合法取值）。"""
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ContentBlockError(f"内容块缺少合法的 {key!r} 字段（非负整数）")
    return value


def _validate_path(path: str) -> str:
    """块路径必须相对 `<data>/` 且不越界（拒绝绝对路径、反斜杠与 .. 上跳）。"""
    if path.startswith("/") or chr(92) in path or ".." in path.split("/"):
        raise ContentBlockError(f"内容块路径非法（须为相对 <data>/ 的 POSIX 路径）：{path!r}")
    return path


def block_from_dict(data: Any) -> ContentBlock:
    """单块解析：按 type 分发到具体块；未知类型原样保留为 `UnknownBlock`。"""
    if not isinstance(data, dict):
        raise ContentBlockError("内容块必须是 JSON 对象")
    btype = data.get("type")
    if not isinstance(btype, str) or not btype:
        raise ContentBlockError("内容块缺少合法的「type」字段")
    if btype == "image":
        return ImageBlock(
            path=_validate_path(_require_str(data, "path")),
            mime=_require_mime(data),
            width=_require_nonneg_int(data, "width"),
            height=_require_nonneg_int(data, "height"),
            size=_require_nonneg_int(data, "bytes"),
            sha256=_require_str(data, "sha256"),
        )
    if btype == "audio":
        return AudioBlock(
            path=_validate_path(_require_str(data, "path")),
            mime=_require_mime(data),
            duration_ms=_require_nonneg_int(data, "duration_ms"),
        )
    if btype == "file":
        return FileBlock(
            path=_validate_path(_require_str(data, "path")),
            mime=_require_mime(data),
            name=_require_str(data, "name"),
        )
    return UnknownBlock(type=btype, raw=dict(data))


def blocks_from_json(value: Any) -> list[ContentBlock] | None:
    """JSONB / JSONL 数组 → 块列表；None 原样返回（= 无块）。"""
    if value is None:
        return None
    if not isinstance(value, list):
        raise ContentBlockError("内容块必须是 JSON 数组或 null")
    return [block_from_dict(item) for item in value]


def blocks_to_json(blocks: list[ContentBlock] | None) -> list[dict[str, Any]] | None:
    """块列表 → JSON 数组；None 原样返回。"""
    if blocks is None:
        return None
    return [block.to_dict() for block in blocks]
