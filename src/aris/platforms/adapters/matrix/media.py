"""媒体：mxc 上传 / 鉴权下载（Matrix 1.11+ 端点；v1 只自动收图）。"""

from __future__ import annotations

from pathlib import Path

from nio import AsyncClient, DownloadError, DownloadResponse, UploadError, UploadResponse


async def upload_image(client: AsyncClient, path: Path) -> str:
    """上传本地图片，返回 mxc:// URI（出站 v1 不用，预留）。"""
    resp = await client.upload(
        data_reader=lambda *_: path.read_bytes(),
        content_type="image/png",
        filename=path.name,
        filesize=path.stat().st_size,
    )
    if isinstance(resp, UploadError):
        raise RuntimeError(f"图片上传失败：{resp.status_code}/{getattr(resp, 'errcode', '?')}")
    assert isinstance(resp, UploadResponse)
    return resp.content_uri


async def download_image(
    client: AsyncClient, mxc_uri: str, dest: Path, max_bytes: int
) -> Path | None:
    """鉴权下载 mxc 图片到 dest；超限（明文 size 或实际字节数）返回 None。"""
    server, media_id = parse_mxc(mxc_uri)
    resp = await client.download(mxc=mxc_uri, server_name=server, media_id=media_id)
    if isinstance(resp, DownloadError):
        raise RuntimeError(f"图片下载失败：{getattr(resp, 'status_code', '?')}")
    assert isinstance(resp, DownloadResponse)
    if max_bytes and resp.body and len(resp.body) > max_bytes:
        return None  # 超限：不落盘（caller 给占位 + 记日志）
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(resp.body)
    return dest


def parse_mxc(uri: str) -> tuple[str, str]:
    """mxc://<server>/<mediaId> → (server, mediaId)。"""
    rest = uri.removeprefix("mxc://")
    server, _, media_id = rest.partition("/")
    return server, media_id


__all__ = ["download_image", "parse_mxc", "upload_image"]
