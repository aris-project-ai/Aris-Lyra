"""请求日志中间件——把 HTTP 请求通过 loguru 记录，SSE 可捕获。"""

from __future__ import annotations

import time
from typing import Any

from loguru import logger
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """记录每个 HTTP 请求到 loguru，供 SSE 实时流捕获。"""

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        """中间件入口：只把警告 / 失败写到控制台，成功请求降到 DEBUG。

        管理后台一次操作会带出很多静态与页面请求；INFO 级全打会把别的模块的
        日志挤掉。2xx / 3xx 留在文件日志里供排查，4xx 记 warning，5xx 记 error。
        """
        start = time.time()
        path = request.url.path
        try:
            response = await call_next(request)
        except Exception:
            if not path.startswith("/static"):
                logger.exception(
                    f"{request.method} {path} → 500 ({(time.time() - start) * 1000:.0f}ms)"
                )
            raise
        duration = (time.time() - start) * 1000

        # 静态资源不记；成功请求只在 DEBUG（默认 INFO 看不见）
        if not path.startswith("/static"):
            line = f"{request.method} {path} → {response.status_code} ({duration:.0f}ms)"
            if response.status_code >= 500:
                logger.error(line)
            elif response.status_code >= 400:
                logger.warning(line)
            else:
                logger.debug(line)

        return response
