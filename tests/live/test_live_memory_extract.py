"""C 类：事件抽取的维护调用（真模型 + 本地 lite 记忆库）。

运行：ARIS_LIVE=1 uv run pytest tests/live/test_memory_extract.py -m live -q

只验「依赖模型基础能力 + 我们的提示词」的部分：模型会不会按提示词调
`memory_write_events` 并给出可解析的事件。扮演体验不验。
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial

import pytest

from aris.memory.maintain import tools as maintenance
from support.live import live_model


def _providers_engine():
    from aris.core.llm.config import load_providers
    from aris.core.llm.engine import LLMEngine
    from aris.infra.settings import get_settings

    providers = load_providers(get_settings().llm_providers_file)
    # 占位阈值给极大值：维护调用不需要首字占位，别让慢模型触发
    return LLMEngine(providers, timeout=300.0, first_token_stall=3600.0)


@pytest.fixture
def lite_library(tmp_path, monkeypatch):
    from aris.infra import paths
    from aris.memory.backends.lite import LiteBackend
    from aris.memory.library import layout, registry, upgrade
    from aris.memory.migrations import MigrationContext

    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    library_id = str(uuid.uuid4())
    path = layout.sqlite_path(library_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    backend = LiteBackend(path)
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.execute(
        "INSERT INTO memory_library (library_id, name, backend, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (library_id, "live", "lite", "2026-12-09T00:00:00", "2026-12-09T00:00:00"),
    )
    backend._conn.commit()
    registry.close_all()
    try:
        yield library_id, backend
    finally:
        registry.close_all()
        backend.close()


@pytest.fixture
def fake_store(monkeypatch):
    """lite 不需要 PG 连接：把 extract 的 store.connect 换成空上下文。"""

    @contextmanager
    def _connect(name, *args, **kwargs):
        assert name == "store.connect"
        yield None

    monkeypatch.setattr("aris.memory.maintain.extract.call", _connect)


def _segment():
    return [
        {
            "role": "user",
            "content": "老张：周六有空吗？一起去打游戏吧，晚上我都有空。",
            "ref": "live:1",
            "occurred_at": "2026-12-01T20:00:00+08:00",
            "session_id": "live",
        },
        {
            "role": "assistant",
            "content": "好啊，那就周六晚上八点，老地方见。",
            "ref": "live:2",
            "occurred_at": "2026-12-01T20:01:00+08:00",
            "session_id": "live",
        },
    ]


def _loop(*, declared: bool):
    from aris.behavior import AgentLoop, ToolRegistry

    registry = ToolRegistry()
    for spec in maintenance.maintenance_tools():
        registry.register_spec(replace(spec, enabled=True) if declared else spec)
    return AgentLoop(_providers_engine(), registry=registry, max_rounds=4)


@pytest.mark.live
def test_extraction_writes_events(lite_library, fake_store) -> None:
    """维护提示词能让模型调写工具并产出至少一条事件。"""
    from aris.memory.maintain.extract import extract_events

    library_id, _ = lite_library
    result = extract_events(
        "c1",
        library_id,
        _segment(),
        model_id=live_model(),
        # 维护调用不需要思考链；"none" 原样透传为 reasoning_effort=none
        # （Ollama 的 OpenAI 端点实测能真正关掉思考,"off" 的 thinking 体它不认）
        runner=partial(_loop(declared=True).iter_events, thinking="none"),
        max_events=5,
        now=datetime.now(UTC),
    )
    assert result.tool_calls >= 1, "模型一次维护工具都没调"
    assert result.events >= 1, "没有写出任何事件"


@pytest.mark.live
def test_extraction_calls_undeclared_tool(lite_library, fake_store) -> None:
    """D 方案的关键假设：工具不在 tools 数组里（只在消息里给 schema）也能被调用。

    这是探针：失败说明「保持工具数组不变」的路线需要调整
    （例如把维护工具追加到数组末尾，接受一次缓存 miss）。
    """
    from aris.memory.maintain.extract import extract_events

    library_id, _ = lite_library
    result = extract_events(
        "c1",
        library_id,
        _segment(),
        model_id=live_model(),
        runner=partial(_loop(declared=False).iter_events, thinking="none"),
        max_events=5,
    )
    assert result.tool_calls >= 1, "模型没有调用未声明的维护工具"
    assert result.events >= 1
