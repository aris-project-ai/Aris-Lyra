"""图片预处理与发送投影（S6 T2）。

正典块类型在 `core.connection.llm.content`（core 不得 import 业务模块）；本模块是 chat 侧的数据
准备层，把 `ImageBlock` 指向的原图变成「可发送」的形态：

- 预处理预览：EXIF 转正、最长边 1280 不放大、编码 <512 KiB 逐级降质（JPEG）、透明 PNG /
  不透明 JPEG、动图均匀抽 9 帧拼 3×3、重编码剥元数据；按内容 hash 缓存在
  `<data>/state/image_previews/`（可重建层）;
- 原图直发（`multimodal.toml [image] send_original = true`）：原字节直出，跳过全部预处理；
- 发送投影：视觉能力可用 → 原生图；否则转述（可配，默认关，按块 sha256 缓存）→ 占位；
  **assistant 消息的资源块一律占位**（协议回放只收 text / thinking / tool_use，DeepSeek 带图 400）。

转述的模型调用由调用方注入（S7 / S9 接线时给真实现）；本模块只管缓存、决策与降级，
所有降级都记 warning、不阻断对话。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from loguru import logger
from PIL import Image, ImageOps

from ..core.connection.llm.content import AudioBlock, ContentBlock, FileBlock, ImageBlock
from ..core.connection.llm.message import MessageRole
from ..infra import paths
from .conf import get_multimodal_config

# 预处理常量（契约见 v1.0.0-plan §4.4「发送前预处理」；实测后再议是否给键）
PREVIEW_MAX_EDGE = 1280  # 预览最长边（只缩不放大）
PREVIEW_MAX_BYTES = 512 * 1024  # 预览编码后须严格小于 512 KiB
JPEG_QUALITY_STEPS: tuple[int, ...] = (90, 80, 70, 60, 50, 40, 30)  # 超限逐级降质
GIF_GRID = 3  # 动图抽帧拼 3×3
GIF_FRAMES = GIF_GRID * GIF_GRID

IMAGE_PLACEHOLDER = "[图片]"
AUDIO_PLACEHOLDER = "[音频]"
FILE_PLACEHOLDER = "[文件]"


@dataclass
class NativeImage:
    """可原生发送的图片（编码字节就绪，mime 为实际编码格式）。"""

    data: bytes
    mime: str


@dataclass
class ProjectedCaption:
    """非视觉模型的转述替代文本。"""

    text: str


@dataclass
class ProjectedPlaceholder:
    """占位文本；reason 记录不出图的原因（供日志与测试断言）。"""

    text: str
    reason: str


# 单块投影产物：原生图 / 转述文本 / 占位
ProjectedItem = NativeImage | ProjectedCaption | ProjectedPlaceholder


def file_sha256(path: Path) -> str:
    """分块计算文件 sha256（原图内容即缓存键）。"""
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _preview_cache_dir() -> Path:
    """预览缓存目录（<data>/state/image_previews/，可重建）。"""
    return paths.state_dir() / "image_previews"


def _caption_cache_dir() -> Path:
    """转述缓存目录（<data>/state/image_captions/，可重建）。"""
    return paths.state_dir() / "image_captions"


def _has_alpha(img: Image.Image) -> bool:
    """是否含透明通道（决定预览用 PNG 还是 JPEG）。"""
    return img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)


def _gif_grid(img: Image.Image) -> Image.Image:
    """动图均匀抽 9 帧拼 3×3 网格（转 RGB，动画信息丢弃）。"""
    total = getattr(img, "n_frames", 1)
    img.seek(0)
    base = img.convert("RGB")
    grid = Image.new("RGB", (base.width * GIF_GRID, base.height * GIF_GRID))
    for idx in range(GIF_FRAMES):
        frame_no = idx * total // GIF_FRAMES
        img.seek(frame_no)
        frame = img.convert("RGB")
        if frame.size != base.size:
            frame = frame.resize(base.size)
        grid.paste(frame, ((idx % GIF_GRID) * base.width, (idx // GIF_GRID) * base.height))
    return grid


def _encode_jpeg(img: Image.Image) -> bytes:
    """JPEG 逐级降质编码，直到严格小于 512 KiB；最低质量仍超限则记 warning 采用之。"""
    data = b""
    for quality in JPEG_QUALITY_STEPS:
        buffer = BytesIO()
        img.save(buffer, format="JPEG", quality=quality)
        data = buffer.getvalue()
        if len(data) < PREVIEW_MAX_BYTES:
            return data
    logger.warning(
        f"图片预览最低质量仍超 {PREVIEW_MAX_BYTES} 字节（{len(data)} B），按最低质量发送"
    )
    return data


def _encode_png(img: Image.Image) -> bytes:
    """PNG 无损编码；超 512 KiB 无质量可降，记 warning 按原样发送（实测后再议）。"""
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    data = buffer.getvalue()
    if len(data) >= PREVIEW_MAX_BYTES:
        logger.warning(
            f"透明 PNG 预览超 {PREVIEW_MAX_BYTES} 字节（无损格式无质量可降），按原样发送"
        )
    return data


def prepare_preview(src: Path) -> Path:
    """原图 → 发送用预览文件，按内容 hash 缓存；返回预览路径（可能直接命中缓存）。"""
    digest = file_sha256(src)
    cache_dir = _preview_cache_dir()
    for candidate in (cache_dir / f"{digest}.png", cache_dir / f"{digest}.jpg"):
        if candidate.is_file():
            return candidate
    cache_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as img:
        animated = bool(getattr(img, "is_animated", False)) and getattr(img, "n_frames", 1) > 1
        if animated:
            work = _gif_grid(img)  # 网格已是 RGB；动画帧无 EXIF 转正需求
            has_alpha = False
        else:
            work = ImageOps.exif_transpose(img)
            has_alpha = _has_alpha(work)
        if work.mode not in ("RGB", "RGBA"):
            work = work.convert("RGBA" if has_alpha else "RGB")
        if max(work.size) > PREVIEW_MAX_EDGE:
            work = ImageOps.contain(work, (PREVIEW_MAX_EDGE, PREVIEW_MAX_EDGE))
        if has_alpha:
            data, mime = _encode_png(work), "image/png"
        else:
            data, mime = _encode_jpeg(work), "image/jpeg"
    target = cache_dir / f"{digest}{'.png' if mime == 'image/png' else '.jpg'}"
    target.write_bytes(data)
    return target


def _absolute_media_path(relative: str) -> Path:
    """块路径相对 `<data>/`（如 `chat/media/.../x.webp`），读取前换算成绝对路径。"""
    return paths.data_root() / relative


def resolve_image_source(path: Path, mime: str, *, send_original: bool) -> NativeImage:
    """按发送模式取图：原图直发或预处理预览；原文件缺失抛 OSError 由调用方降级。"""
    if send_original:
        return NativeImage(data=path.read_bytes(), mime=mime)
    preview = prepare_preview(path)
    preview_mime = "image/png" if preview.suffix == ".png" else "image/jpeg"
    return NativeImage(data=preview.read_bytes(), mime=preview_mime)


def _project_caption(
    block: ImageBlock,
    *,
    send_original: bool,
    describe: Callable[[bytes, str], str],
) -> ProjectedItem:
    """转述通路：按块 sha256 查缓存 → 调 describe 生成 → 写缓存；任何失败降级占位。"""
    cache = _caption_cache_dir() / f"{block.sha256}.txt"
    if cache.is_file():
        return ProjectedCaption(text=cache.read_text(encoding="utf-8"))
    try:
        source = resolve_image_source(
            _absolute_media_path(block.path), block.mime, send_original=send_original
        )
        text = describe(source.data, source.mime).strip()
        if not text:
            raise ValueError("转述结果为空")
    except Exception as exc:  # noqa: BLE001 —— 转述失败退回占位，不阻断对话
        logger.warning(f"图片转述失败（sha256={block.sha256[:12]}）：{exc}；降级占位")
        return ProjectedPlaceholder(text=IMAGE_PLACEHOLDER, reason="caption_failed")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(text, encoding="utf-8")
    return ProjectedCaption(text=text)


def _project_one(
    block: ContentBlock,
    *,
    role: str,
    vision_capable: bool,
    send_original: bool,
    caption_enabled: bool,
    describe: Callable[[bytes, str], str] | None,
) -> ProjectedItem:
    """单块投影决策。"""
    if isinstance(block, ImageBlock):
        if role == MessageRole.ASSISTANT:
            return ProjectedPlaceholder(text=IMAGE_PLACEHOLDER, reason="assistant_role")
        if not vision_capable:
            if not caption_enabled or describe is None:
                return ProjectedPlaceholder(text=IMAGE_PLACEHOLDER, reason="no_vision")
            return _project_caption(block, send_original=send_original, describe=describe)
        try:
            source = resolve_image_source(
                _absolute_media_path(block.path), block.mime, send_original=send_original
            )
        except OSError as exc:
            logger.warning(f"图片源文件读取失败（{block.path}）：{exc}；降级占位")
            return ProjectedPlaceholder(text=IMAGE_PLACEHOLDER, reason="source_missing")
        return NativeImage(data=source.data, mime=source.mime)
    if isinstance(block, AudioBlock):
        return ProjectedPlaceholder(text=AUDIO_PLACEHOLDER, reason="audio_not_projected")
    if isinstance(block, FileBlock):
        return ProjectedPlaceholder(text=FILE_PLACEHOLDER, reason="file_not_projected")
    logger.warning(f"未知内容块 type={block.type!r}，投影降级占位")
    return ProjectedPlaceholder(text=f"[不支持的内容:{block.type}]", reason="unknown_type")


def project_message_blocks(
    role: str,
    blocks: list[ContentBlock] | None,
    *,
    vision_capable: bool,
    send_original: bool | None = None,
    caption_enabled: bool | None = None,
    describe: Callable[[bytes, str], str] | None = None,
) -> list[ProjectedItem]:
    """把一条消息的块数组投影成「可发给模型」的条目列表。

    - assistant 消息：资源块一律占位（见模块 docstring）；
    - 图片：视觉可用 → `NativeImage`；否则转述（enabled 且 describe 已注入）→ 占位；
    - 音频 / 文件 / 未知：v1 一律占位（文件原生投影随 S7 定）。

    `send_original` / `caption_enabled` 传 None 时读 `multimodal.toml`（每次调用现读，文件极小）。
    """
    if blocks is None:
        return []
    config = get_multimodal_config()
    original = send_original if send_original is not None else config.image.send_original
    caption_on = caption_enabled if caption_enabled is not None else config.image_caption.enabled
    return [
        _project_one(
            block,
            role=role,
            vision_capable=vision_capable,
            send_original=original,
            caption_enabled=caption_on,
            describe=describe,
        )
        for block in blocks
    ]
