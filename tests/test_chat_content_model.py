"""S6 内容块模型测试：构造、序列化、校验、roundtrip 与未知类型兜底。"""

import pytest

from aris.core.llm.content import (
    AudioBlock,
    ContentBlockError,
    FileBlock,
    ImageBlock,
    UnknownBlock,
    block_from_dict,
    blocks_from_json,
    blocks_to_json,
)
from aris.core.llm.message import Message


def image_dict() -> dict:
    """合法 ImageBlock 的 JSON 形态（与 §8.2 定稿字段一致）。"""
    return {
        "type": "image",
        "path": "chat/media/2026/x.webp",
        "mime": "image/webp",
        "width": 1280,
        "height": 720,
        "bytes": 483210,
        "sha256": "abc123",
    }


def test_image_block_to_dict_exact_keys() -> None:
    block = ImageBlock(
        path="chat/media/2026/x.webp",
        mime="image/webp",
        width=1280,
        height=720,
        size=483210,
        sha256="abc",
    )
    assert block.to_dict() == {
        "type": "image",
        "path": "chat/media/2026/x.webp",
        "mime": "image/webp",
        "width": 1280,
        "height": 720,
        "bytes": 483210,
        "sha256": "abc",
    }


def test_image_block_roundtrip() -> None:
    data = image_dict()
    block = block_from_dict(data)
    assert isinstance(block, ImageBlock)
    assert block.to_dict() == data


def test_audio_block_roundtrip() -> None:
    data = {"type": "audio", "path": "chat/media/x.opus", "mime": "audio/ogg", "duration_ms": 1234}
    block = block_from_dict(data)
    assert isinstance(block, AudioBlock)
    assert block.to_dict() == data


def test_file_block_roundtrip() -> None:
    data = {
        "type": "file",
        "path": "chat/media/x.pdf",
        "mime": "application/pdf",
        "name": "报告.pdf",
    }
    block = block_from_dict(data)
    assert isinstance(block, FileBlock)
    assert block.to_dict() == data


def test_unknown_block_preserved_as_is() -> None:
    raw = {"type": "video", "foo": 1, "nested": {"a": 2}}
    block = block_from_dict(raw)
    assert isinstance(block, UnknownBlock)
    assert block.type == "video"
    assert block.to_dict() == raw


def test_blocks_from_json_none_passthrough() -> None:
    assert blocks_from_json(None) is None


def test_blocks_to_json_none_passthrough() -> None:
    assert blocks_to_json(None) is None


def test_blocks_from_json_empty_list() -> None:
    assert blocks_from_json([]) == []


def test_blocks_from_json_mixed_with_unknown() -> None:
    data = [image_dict(), {"type": "sticker", "emoji": "x"}]
    blocks = blocks_from_json(data)
    assert blocks is not None
    assert isinstance(blocks[0], ImageBlock)
    assert isinstance(blocks[1], UnknownBlock)
    assert blocks_to_json(blocks) == data


def test_blocks_from_json_non_list_raises() -> None:
    with pytest.raises(ContentBlockError):
        blocks_from_json({"type": "image"})


def test_missing_required_field_raises() -> None:
    data = image_dict()
    del data["sha256"]
    with pytest.raises(ContentBlockError):
        block_from_dict(data)


def test_invalid_mime_raises() -> None:
    data = image_dict()
    data["mime"] = "webp"
    with pytest.raises(ContentBlockError):
        block_from_dict(data)


def test_bool_is_not_valid_int() -> None:
    data = image_dict()
    data["width"] = True
    with pytest.raises(ContentBlockError):
        block_from_dict(data)


def test_non_dict_raises() -> None:
    with pytest.raises(ContentBlockError):
        block_from_dict("image")


def test_missing_type_raises() -> None:
    with pytest.raises(ContentBlockError):
        block_from_dict({"path": "x"})


def test_message_blocks_default_none() -> None:
    message = Message(role="user", content="hi")
    assert message.blocks is None


def test_message_accepts_blocks() -> None:
    block = block_from_dict(image_dict())
    message = Message(role="user", content="看这张图", blocks=[block])
    assert message.blocks is not None
    assert message.blocks[0].to_dict() == image_dict()


def test_backslash_path_rejected() -> None:
    data = image_dict()
    data["path"] = "chat/media" + chr(92) + "x.webp"
    with pytest.raises(ContentBlockError):
        block_from_dict(data)


@pytest.mark.parametrize(
    "bad_path",
    [
        "/abs/x.webp",
        "chat/media/../secrets.toml",
        "",
    ],
)
def test_invalid_path_raises(bad_path: str) -> None:
    data = image_dict()
    data["path"] = bad_path
    with pytest.raises(ContentBlockError):
        block_from_dict(data)
