"""embedding 用例的跳过判据：只认「没装」，不认「算不出来」。

背景：探针曾去调已退役的 Bekko provider，在任何机器上都返回「不可用」，于是带
`embedding` 标记的用例永远被跳过、没人发现。这里守住新的口径——没装才跳过，
装了却坏必须把异常原样抛出去。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from support.embedding import embedding_skip_reason, requires_embedding


@requires_embedding
def test_provisioned_environment_is_not_skipped() -> None:
    """装齐了就不给跳过理由（没装的机器上这条用例自己会被跳过）。"""
    assert embedding_skip_reason() is None


def test_disabled_module_is_a_skip_reason(monkeypatch) -> None:
    from aris.infra import modules

    monkeypatch.setattr(modules, "module_enabled", lambda name: False)
    assert "inference 模块已关闭" in (embedding_skip_reason() or "")


def test_missing_runtime_is_a_skip_reason(monkeypatch, tmp_path) -> None:
    """没装推理运行时：跳过并提示该装什么（不靠起 worker 才发现）。"""
    import aris.inference.runtime.layout as layout

    monkeypatch.setattr(
        layout, "path_for", lambda *a, **k: SimpleNamespace(python=tmp_path / "python")
    )
    reason = embedding_skip_reason() or ""
    assert "未安装推理运行时" in reason
    assert "aris inference runtime install" in reason


def test_missing_model_is_a_skip_reason(monkeypatch, tmp_path) -> None:
    """没下载 embedding 模型：跳过，原因用服务自己给的提示。"""
    import aris.inference.runtime.layout as layout
    from aris.inference.embed import EmbeddingError, EmbeddingService

    runtime_python = tmp_path / "python"
    runtime_python.write_text("")
    monkeypatch.setattr(layout, "path_for", lambda *a, **k: SimpleNamespace(python=runtime_python))

    def _no_model(self):
        raise EmbeddingError(
            "没有可用的 embedding 模型：先跑 `aris inference models add`", code="model.not_found"
        )

    monkeypatch.setattr(EmbeddingService, "_pick_model", _no_model)
    assert "aris inference models add" in (embedding_skip_reason() or "")


def test_broken_embedding_is_not_skipped(monkeypatch, tmp_path) -> None:
    """装了却坏：异常必须原样抛出，由用例报错——不能被当成「没装」吞掉。"""
    import aris.inference.runtime.layout as layout
    from aris.inference.embed import EmbeddingError, EmbeddingService

    runtime_python = tmp_path / "python"
    runtime_python.write_text("")
    monkeypatch.setattr(layout, "path_for", lambda *a, **k: SimpleNamespace(python=runtime_python))

    def _broken(self):
        raise EmbeddingError("worker 起不来", code="worker.crashed")

    monkeypatch.setattr(EmbeddingService, "_pick_model", _broken)
    with pytest.raises(EmbeddingError, match="worker 起不来"):
        embedding_skip_reason()


def test_requires_embedding_only_marks() -> None:
    """装饰器只打标记，不在装饰时做任何判断。"""

    @requires_embedding
    def _sample() -> None:
        pass

    marks = [m for m in getattr(_sample, "pytestmark", []) if m.name == "embedding"]
    assert len(marks) == 1
    assert all(m.name != "skipif" for m in getattr(_sample, "pytestmark", []))
