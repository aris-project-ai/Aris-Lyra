"""Matrix 媒体下载回归：matrix-nio 的 download() 只接受 mxc 参数。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from nio import DownloadResponse

from aris.platforms.adapters.matrix import media


def test_download_image_uses_mxc_only(tmp_path: Path) -> None:
    """同时传 server_name / media_id 会触发 nio TypeError，真机收图必失败。"""
    seen: list[dict] = []

    class _FakeClient:
        async def download(self, **kwargs):
            seen.append(kwargs)
            return DownloadResponse(b"\x89PNG", "image/png", "s9.png")

    dest = tmp_path / "s9.bin"
    result = asyncio.run(media.download_image(_FakeClient(), "mxc://localhost/abc", dest, 1024))
    assert result == dest
    assert dest.read_bytes() == b"\x89PNG"
    assert seen == [{"mxc": "mxc://localhost/abc"}]
