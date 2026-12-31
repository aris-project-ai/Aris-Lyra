"""WebUI 请求日志的级别：成功降 DEBUG，4xx WARNING，5xx ERROR。

管理后台的 HTTP 请求太多，INFO 级全打会挤掉别的模块；这里钉死分级，
静态资源不记。
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from loguru import logger

from aris.webui.middleware import RequestLoggingMiddleware


@pytest.fixture
def messages():
    captured: list[str] = []
    sink_id = logger.add(
        lambda message: captured.append(f"{message.record['level'].name} {message}"),
        level="DEBUG",
    )
    try:
        yield captured
    finally:
        logger.remove(sink_id)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.add_middleware(RequestLoggingMiddleware)

    @app.get("/ok")
    def ok() -> dict:
        return {"ok": True}

    @app.get("/missing")
    def missing() -> JSONResponse:
        return JSONResponse({"error": "missing"}, status_code=404)

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("boom")

    return TestClient(app, raise_server_exceptions=False)


def test_request_log_levels(client, messages) -> None:
    assert client.get("/ok").status_code == 200
    assert client.get("/missing").status_code == 404
    assert client.get("/boom").status_code == 500

    ok = [line for line in messages if "GET /ok" in line]
    missing = [line for line in messages if "GET /missing" in line]
    boom = [line for line in messages if "GET /boom" in line]
    assert ok and ok[0].startswith("DEBUG")
    assert missing and missing[0].startswith("WARNING")
    assert boom and boom[0].startswith("ERROR")
