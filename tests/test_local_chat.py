"""T8：inference.chat 契约 + make_local_provider 本地投影的 mock worker 端到端测试。"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pytest

from aris.core.connection.llm.config import LLMModel, make_local_provider
from aris.core.connection.llm.engine import LLMEngine
from aris.core.connection.llm.message import plain_chat
from aris.inference.worker.client import WorkerClient
from aris.inference.worker.mock import serve_socket
from aris.service.inference import chat as bus_inference_chat
from aris.service.inference.models import local_chat_models as bus_local_chat_models


@pytest.fixture
def mock_worker_client(tmp_path: Path):
    """起一个进程内 mock worker，返回连上的 WorkerClient。"""
    sock = tmp_path / "worker.sock"
    stop = serve_socket(sock)
    client = WorkerClient(sock)
    client.connect()
    yield client
    client.close()
    stop()


def test_inference_chat_streams_from_mock_worker(
    monkeypatch: pytest.MonkeyPatch, mock_worker_client: WorkerClient
) -> None:
    """inference.chat 契约已绑定，经调度器租约消费 worker 的 chat.delta / chat.end。"""
    import aris.inference.chat as chat_impl

    class _LeaseModel:
        client = mock_worker_client

    @contextmanager
    def _lease(model_id: str, *, timeout_s: float = 60.0):
        yield _LeaseModel()

    class _FakeScheduler:
        lease = staticmethod(_lease)

    monkeypatch.setattr(chat_impl, "scheduler", lambda: _FakeScheduler())
    assert bus_inference_chat.bound
    deltas = list(
        bus_inference_chat(
            "demo",
            [{"role": "user", "content": "你好世界"}],
            budget_s=30.0,
        )
    )
    assert "".join(d.content for d in deltas) == "你好世界"
    assert deltas[-1].finish_reason == "stop"


def test_local_provider_projection_end_to_end(
    monkeypatch: pytest.MonkeyPatch, mock_worker_client: WorkerClient
) -> None:
    """make_local_provider 投影 + LLMEngine 本地条目经 inference.chat 出文本。"""
    import aris.inference.chat as chat_impl
    from aris.core.connection.llm.config import ProviderConfig

    class _LeaseModel:
        client = mock_worker_client

    @contextmanager
    def _lease(model_id: str, *, timeout_s: float = 60.0):
        assert model_id == "demo"
        yield _LeaseModel()

    class _FakeScheduler:
        lease = staticmethod(_lease)

    monkeypatch.setattr(chat_impl, "scheduler", lambda: _FakeScheduler())
    provider = make_local_provider(
        [LLMModel(id="demo", name="Demo", request_name="demo", model_kind="chat")]
    )
    assert provider.origin == "local"
    engine = LLMEngine(
        ProviderConfig(default_model="local/demo", providers=[provider]),
        timeout=30.0,
        first_token_stall=3600.0,
        error_mode="off",
    )
    out = "".join(engine.stream(plain_chat("local/demo", "本地回显")))
    assert out == "本地回显"


def test_local_chat_models_bound() -> None:
    """本地模型投影契约已绑定（inference 装配时）。"""
    assert bus_local_chat_models.bound
    assert isinstance(bus_local_chat_models(), list)
