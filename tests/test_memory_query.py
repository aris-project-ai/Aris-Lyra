"""检索查询向量：取到就用，取不到就降级关键词。"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from aris.memory.recall import query as query_mod
from aris.memory.recall.query import embed_query


def test_embed_query_returns_first_vector(monkeypatch) -> None:
    def fake_embed(texts):
        return [[0.1, 0.2]]

    fake_embed.bound = True
    monkeypatch.setattr(query_mod, "bus_store_embed_run", fake_embed)
    assert embed_query("预算") == [0.1, 0.2]


def test_embed_query_degrades_on_failure(monkeypatch) -> None:
    def boom(texts):
        raise RuntimeError("模型不可用")

    boom.bound = True
    monkeypatch.setattr(query_mod, "bus_store_embed_run", boom)
    assert embed_query("预算") is None


def test_embed_query_empty_text() -> None:
    assert embed_query("   ") is None


def test_memory_search_passes_query_vector(monkeypatch) -> None:
    """工具入口要把查询向量交给 retrieve（否则向量通路永远为空）。"""
    from aris.memory import tools

    @contextmanager
    def fake_scope(context=None):
        yield SimpleNamespace(usable=True, cid="c1", backend=object())

    captured: dict = {}

    def fake_retrieve(*args, **kwargs):
        captured.update(kwargs)
        return []

    import importlib

    monkeypatch.setattr(tools, "memory_scope", fake_scope)
    monkeypatch.setattr("aris.memory.recall.query.embed_query", lambda text: [0.5])
    retrieve_mod = importlib.import_module("aris.memory.recall.retrieve")
    monkeypatch.setattr(retrieve_mod, "retrieve", fake_retrieve)
    tools.memory_search("吉他")

    assert captured["query_vector"] == [0.5]
