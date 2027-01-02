"""S6 内容块模型测试：构造、序列化、校验、roundtrip 与未知类型兜底；T2 预处理与投影。"""

from pathlib import Path

import pytest
from PIL import Image

from aris.chat.content import (
    IMAGE_PLACEHOLDER,
    NativeImage,
    ProjectedCaption,
    ProjectedPlaceholder,
    file_sha256,
    prepare_preview,
    project_message_blocks,
    resolve_image_source,
)
from aris.core.connection.llm.content import (
    AudioBlock,
    ContentBlockError,
    FileBlock,
    ImageBlock,
    UnknownBlock,
    block_from_dict,
    blocks_from_json,
    blocks_to_json,
)
from aris.core.connection.llm.message import Message
from aris.infra import paths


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


# ---------- T2：预处理与发送投影 ----------


@pytest.fixture()
def data_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把 <data>/ 重定向到临时目录（块路径解析与预览 / 转述缓存都落在里面）。"""
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    media = tmp_path / "chat" / "media"
    media.mkdir(parents=True, exist_ok=True)
    return tmp_path


def _make_jpeg(path: Path, size: tuple[int, int] = (2000, 1500)) -> Path:
    Image.new("RGB", size, "orange").save(path, format="JPEG")
    return path


def _image_block(
    path: Path, relative: str = "chat/media/src.jpg", mime: str = "image/jpeg"
) -> ImageBlock:
    return ImageBlock(
        path=relative,
        mime=mime,
        width=2000,
        height=1500,
        size=path.stat().st_size,
        sha256=file_sha256(path),
    )


def test_preview_scales_down_and_caches(data_env: Path) -> None:
    src = _make_jpeg(data_env / "src.jpg")
    preview = prepare_preview(src)
    with Image.open(preview) as out:
        assert max(out.size) == 1280
    first = preview.stat().st_mtime_ns
    assert prepare_preview(src) == preview
    assert preview.stat().st_mtime_ns == first  # 第二次命中缓存，未重写


def test_preview_no_upscale(data_env: Path) -> None:
    src = _make_jpeg(data_env / "small.jpg", (500, 400))
    preview = prepare_preview(src)
    with Image.open(preview) as out:
        assert out.size == (500, 400)


def test_preview_exif_transposed(data_env: Path) -> None:
    src = data_env / "rotated.jpg"
    img = Image.new("RGB", (200, 100), "green")
    exif = Image.Exif()
    exif[274] = 6  # orientation：显示时顺时针转 90°
    img.save(src, format="JPEG", exif=exif)
    preview = prepare_preview(src)
    with Image.open(preview) as out:
        assert out.size == (100, 200)


def test_preview_transparent_becomes_png(data_env: Path) -> None:
    src = data_env / "alpha.png"
    Image.new("RGBA", (300, 200), (255, 0, 0, 128)).save(src, format="PNG")
    preview = prepare_preview(src)
    assert preview.suffix == ".png"


def test_preview_animated_gif_grid(data_env: Path) -> None:
    src = data_env / "anim.gif"
    frames = [Image.new("RGB", (100, 80), color) for color in ("red", "blue")]
    frames[0].save(src, format="GIF", save_all=True, append_images=frames[1:], duration=100, loop=0)
    preview = prepare_preview(src)
    with Image.open(preview) as out:
        assert out.size == (300, 240)  # 3×3 网格，帧尺寸 100×80


def test_resolve_original_vs_preview(data_env: Path) -> None:
    src = _make_jpeg(data_env / "chat" / "media" / "src.jpg")
    block = _image_block(src, "chat/media/src.jpg")
    original = resolve_image_source(src, block.mime, send_original=True)
    assert original.data == src.read_bytes()
    assert original.mime == "image/jpeg"
    preview = resolve_image_source(src, block.mime, send_original=False)
    assert preview.data != src.read_bytes()  # 重编码过
    assert preview.mime == "image/jpeg"


def test_project_assistant_image_placeholder(data_env: Path) -> None:
    src = _make_jpeg(data_env / "chat" / "media" / "src.jpg")
    block = _image_block(src, "chat/media/src.jpg")
    items = project_message_blocks("assistant", [block], vision_capable=True)
    assert items == [ProjectedPlaceholder(text=IMAGE_PLACEHOLDER, reason="assistant_role")]


def test_project_vision_native_original(data_env: Path) -> None:
    src = _make_jpeg(data_env / "chat" / "media" / "src.jpg")
    block = _image_block(src, "chat/media/src.jpg")
    items = project_message_blocks("user", [block], vision_capable=True, send_original=True)
    assert isinstance(items[0], NativeImage)
    assert items[0].data == src.read_bytes()


def test_project_no_vision_placeholder(data_env: Path) -> None:
    src = _make_jpeg(data_env / "chat" / "media" / "src.jpg")
    block = _image_block(src, "chat/media/src.jpg")
    items = project_message_blocks("user", [block], vision_capable=False, caption_enabled=False)
    assert items == [ProjectedPlaceholder(text=IMAGE_PLACEHOLDER, reason="no_vision")]


def test_project_caption_cache(data_env: Path) -> None:
    src = _make_jpeg(data_env / "chat" / "media" / "src.jpg")
    block = _image_block(src, "chat/media/src.jpg")
    calls: list[int] = []

    def describe(data: bytes, mime: str) -> str:
        calls.append(1)
        return "一只橘猫趴在键盘上"

    first = project_message_blocks(
        "user",
        [block],
        vision_capable=False,
        caption_enabled=True,
        send_original=False,
        describe=describe,
    )
    assert isinstance(first[0], ProjectedCaption)
    assert first[0].text == "一只橘猫趴在键盘上"
    second = project_message_blocks(
        "user",
        [block],
        vision_capable=False,
        caption_enabled=True,
        send_original=False,
        describe=describe,
    )
    assert isinstance(second[0], ProjectedCaption)
    assert len(calls) == 1  # 第二次命中缓存，未再调用转述


def test_project_caption_failure_placeholder(data_env: Path) -> None:
    src = _make_jpeg(data_env / "chat" / "media" / "src.jpg")
    block = _image_block(src, "chat/media/src.jpg")

    def broken(data: bytes, mime: str) -> str:
        raise RuntimeError("视觉模型不可用")

    items = project_message_blocks(
        "user",
        [block],
        vision_capable=False,
        caption_enabled=True,
        send_original=False,
        describe=broken,
    )
    assert items == [ProjectedPlaceholder(text=IMAGE_PLACEHOLDER, reason="caption_failed")]


def test_project_audio_file_unknown_placeholders() -> None:
    from aris.core.connection.llm.content import AudioBlock, UnknownBlock

    items = project_message_blocks(
        "user",
        [
            AudioBlock(path="chat/media/a.opus", mime="audio/ogg", duration_ms=10),
            FileBlock(path="chat/media/f.pdf", mime="application/pdf", name="报告.pdf"),
            UnknownBlock(type="sticker", raw={"type": "sticker"}),
        ],
        vision_capable=True,
    )
    assert [item.text for item in items] == [
        "[音频]",
        "[文件]",
        "[不支持的内容:sticker]",
    ]


def test_project_blocks_none_returns_empty() -> None:
    assert project_message_blocks("user", None, vision_capable=True) == []


# ---------- T7：时间感知 ----------


def test_format_time_line() -> None:
    import datetime

    from aris.chat.session import format_time_line

    now = datetime.datetime(2026, 12, 4, 1, 30)
    assert format_time_line(now) == "[当前时间 2026-12-04 01:30 周五]"
    offset = now.astimezone().strftime("%z")
    expected = "[当前时间 2026-12-04 01:30 周五 UTC" + offset[:3] + ":" + offset[3:] + "]"
    assert format_time_line(now, show_timezone=True) == expected


def test_time_awareness_due_semantics() -> None:
    import datetime

    from aris.chat.session import TimeAwareness

    awareness = TimeAwareness(enabled=False, refresh_minutes=30, show_timezone=False)
    assert not awareness.due(datetime.datetime.now())  # 关闭 → 永不注入
    awareness.enabled = True
    assert awareness.due(datetime.datetime.now())  # 新会话：last_known 为 None → 首轮补
    now = datetime.datetime.now()
    awareness.mark_known(now)
    assert not awareness.due(now)  # 刚知道 → 不注入
    assert awareness.due(now + datetime.timedelta(minutes=31))  # 超过保鲜期 → 注入
    awareness.reset()
    assert awareness.last_known is None


def test_build_request_injects_only_into_copy() -> None:
    import datetime
    from types import SimpleNamespace

    from aris.chat.session import ChatSession
    from aris.core.connection.llm.message import MessageRole

    fake_runtime = SimpleNamespace(
        engine=SimpleNamespace(
            providers=SimpleNamespace(
                all_model_ids=lambda: [],
                all_model_refs=lambda: [],
                chat_models=lambda: [],
                resolve_default_model=lambda: "p/m",
                default_model="p/m",
            )
        ),
        registry=None,
        system_prompt=lambda prompt: prompt,
    )
    session = ChatSession(runtime=fake_runtime, tools_enabled=False, system_prompt="SYS")
    session._awareness.enabled = True
    now = datetime.datetime.now()
    session.history.append(Message(role=MessageRole.USER, content="你好"))
    session._history_stamps.append(now)
    request = session._build_request()
    # 注入只进请求副本：末条 user 消息最前有时间行；原历史不变
    assert request[-1].content.startswith("[当前时间 ")
    assert request[-1].content.endswith("你好")
    assert session.history[-1].content == "你好"
    assert session._awareness.last_known is not None  # 本注入刷新保鲜期
