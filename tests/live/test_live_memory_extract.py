"""C 类：事件抽取的维护调用（真模型 + 本地 lite 记忆库）。

运行：ARIS_LIVE=1 uv run pytest tests/live/test_live_memory_extract.py -m live -q

只验「依赖模型基础能力 + 我们的提示词」的部分：模型会不会按提示词调
`memory_write_events` 并给出可解析的事件。扮演体验不验。
"""

from __future__ import annotations

import pytest

from support import memory_live
from support.live import live_model


@pytest.fixture
def lite_library(tmp_path, monkeypatch):
    with memory_live.lite_library(tmp_path, monkeypatch) as pair:
        yield pair


@pytest.fixture
def fake_store(monkeypatch):
    with memory_live.patch_store(monkeypatch):
        yield


def _segment() -> list[dict]:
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


@pytest.mark.live
def test_extraction_writes_events(lite_library, fake_store) -> None:
    """维护提示词能让模型调写工具并产出至少一条事件。"""
    library_id, backend = lite_library
    result, _entries = memory_live.run_extract(
        backend, library_id, _segment(), live_model(), cid="c1", declared=True
    )
    assert result.tool_calls >= 1, "模型一次维护工具都没调"
    assert result.events >= 1, "没有写出任何事件"


@pytest.mark.live
def test_extraction_calls_undeclared_tool(lite_library, fake_store) -> None:
    """D 方案的关键假设：工具不在 tools 数组里（只在消息里给 schema）也能被调用。

    这是探针：失败说明「保持工具数组不变」的路线需要调整
    （例如把维护工具追加到数组末尾，接受一次缓存 miss）。
    """
    library_id, backend = lite_library
    result, _entries = memory_live.run_extract(
        backend, library_id, _segment(), live_model(), cid="c1", declared=False
    )
    assert result.tool_calls >= 1, "模型没有调用未声明的维护工具"
    assert result.events >= 1
