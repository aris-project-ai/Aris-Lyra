"""测试所需外部依赖的 marker（PG / embedding / 回归样例）。

测试只声明「需要什么」，**跑不跑由渠道决定**：

- 本地与普通 PR：缺依赖就 skip，套件照常绿；
- CI 的 integration job：设 `ARIS_REQUIRE_PG=1` / `ARIS_REQUIRE_EMBEDDING=1`，
  缺服务直接失败，不让集成档静默跳过；
- alpha / fork：CI 用 `-m "not pg and not embedding"` 只跑轻量档。

marker 名与 `pyproject.toml` 的登记保持一致（`--strict-markers` 会抓拼错）。
"""

from __future__ import annotations

import os

import pytest

from support.embedding import embedding_probe_error, requires_embedding


def pg_available() -> bool:
    """本机是否有可连的 PostgreSQL。"""
    try:
        from aris.store import detect, is_running

        return bool(is_running(detect()))
    except Exception:  # noqa: BLE001 —— 探针失败一律视为不可用，避免收集期报错
        return False


# 组合 marker：既声明类别，又保留「缺依赖就 skip」的本地友好行为。
# pytest 的 MarkDecorator 不会把另一个 MarkDecorator 合并进来，所以这里手工逐个应用。
pg_marks = [
    pytest.mark.pg,
    pytest.mark.skipif(not pg_available(), reason="PostgreSQL 未运行（先 aris db start）"),
]


def requires_pg(func):
    """同时打上 pg 类别与「缺依赖就 skip」。"""
    for mark in pg_marks:
        func = mark(func)
    return func


def require_services() -> None:
    """集成 job 的保险：声明需要就不许静默 skip。"""
    if os.environ.get("ARIS_REQUIRE_PG") == "1" and not pg_available():
        pytest.exit("ARIS_REQUIRE_PG=1 但 PostgreSQL 不可用", returncode=1)
    if os.environ.get("ARIS_REQUIRE_EMBEDDING") == "1":
        error = embedding_probe_error()
        if error is not None:
            pytest.exit(f"ARIS_REQUIRE_EMBEDDING=1 但本地 embedding 不可用：{error}", returncode=1)


__all__ = [
    "pg_available",
    "pg_marks",
    "require_services",
    "requires_embedding",
    "requires_pg",
]
