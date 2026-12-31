"""契约模块（路径自动派生）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aris.core.http import HttpResponse

from aris.core.bus import service


@service
def request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: str | None = None,
    timeout: float = 20.0,
    follow_redirects: bool = True,
    session: str | None = None,
) -> HttpResponse:
    """发起一次 HTTP 请求，返回 HttpResponse。"""
    raise NotImplementedError


__all__ = [
    "request",
]
