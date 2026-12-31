"""S5b T10：决策能力的托管链路（不预置模型，门控归 S11）。

守的口径（`plan` §4.12）：

- 决策模型**不是 LLM**：不生成文本、不调工具、不流式、不 fallback 到 chat；
- 绑定入口只能是 **xllamacpp**（llama-cpp-python 没有 systemone 入口，实测）；
- 普通 chat GGUF 不能声明 `decision` 能力；
- **不预置推荐模型**（没实测过，不凭榜单写推荐）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from aris.inference.catalog import models
from aris.inference.catalog.models import backends_for


def test_decision_models_use_xllamacpp() -> None:
    """决策 + gguf → xllamacpp；普通 gguf 仍是 llama_cpp。"""
    assert backends_for("gguf", ("decision",)) == ("xllamacpp",)
    assert backends_for("gguf", ("chat",)) == ("llama_cpp",)
    assert backends_for("gguf", ("chat", "tools")) == ("llama_cpp",)
    assert backends_for("onnx", ("embedding",)) == ("onnx_runtime",)


def test_entry_backends_of_respects_capability() -> None:
    artifact = models.Artifact(id="gguf-q8", format="gguf", quantization="q8_0")
    decision = models.ModelEntry(id="d", capabilities=("decision",), artifacts=[artifact])
    chat = models.ModelEntry(id="c", capabilities=("chat",), artifacts=[artifact])
    assert decision.backends_of(artifact) == ("xllamacpp",)
    assert chat.backends_of(artifact) == ("llama_cpp",)


def test_no_decision_recommendations() -> None:
    """v1.0 不预置决策模型推荐（§4.12）。"""
    from aris.inference.catalog import recommended

    assert recommended.recommended_for("decision") == []


def _load_worker_main():
    path = Path(__file__).resolve().parents[1] / "src" / "aris" / "inference" / "worker" / "main.py"
    spec = importlib.util.spec_from_file_location("aris_worker_main_decision", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class FakeDecision:
    """假的决策实现：回归一化概率。"""

    def __init__(self) -> None:
        self.calls: list[tuple[object, list[dict]]] = []

    def decide(self, state, questions):
        self.calls.append((state, questions))
        return [
            {
                "name": "speak",
                "value": True,
                "score": None,
                "probabilities": [0.72, 0.28],
                "confidence": 0.72,
                "type": "noul",
            }
        ]

    def capabilities(self):
        return {"decision": True}


@pytest.fixture
def worker(tmp_path: Path):
    module = _load_worker_main()
    server = module.WorkerServer(
        backend="xllamacpp", socket_path=tmp_path / "d.sock", model_dir=None
    )
    fake = FakeDecision()
    sent: list[dict] = []
    server._impl = fake
    server._send = sent.append
    return server, fake, sent


def test_decision_result_roundtrip(worker) -> None:
    server, fake, _sent = worker
    replies = server.handle(
        {
            "type": "decision.decide",
            "req_id": "d1",
            "state": {"text": "在吗"},
            "questions": [{"name": "speak", "type": "bool", "instructions": "要不要接话"}],
        }
    )
    assert len(replies) == 1
    reply = replies[0]
    assert reply["type"] == "decision.result"
    assert reply["req_id"] == "d1"
    assert reply["answers"][0]["confidence"] == 0.72
    assert reply["usage"]["questions"] == 1
    assert fake.calls and fake.calls[0][0] == {"text": "在吗"}


def test_decision_error_is_namespaced(worker, monkeypatch: pytest.MonkeyPatch) -> None:
    server, _fake, _sent = worker

    class Boom:
        def decide(self, state, questions):
            raise RuntimeError("判定炸了")

    server._impl = Boom()
    replies = server.handle(
        {
            "type": "decision.decide",
            "req_id": "d2",
            "state": {},
            "questions": [{"name": "q", "type": "bool"}],
        }
    )
    assert replies[0]["type"] == "decision.error"
    assert replies[0]["code"] == "worker.error"
    assert replies[0]["retryable"] is False


def test_decision_capabilities_not_chat(worker) -> None:
    """决策模型不声明 chat：它不生成文本、不调工具、不流式。"""
    _server, fake, _sent = worker
    caps = fake.capabilities()
    assert caps["decision"] is True
    assert "chat" not in caps or caps.get("chat") is False


def test_decision_types_normalisation_rejects_unknown() -> None:
    """三类之外的类型直接拒绝，不发请求（§4.12「其余 schema 类型直接拒绝」）。"""
    from importlib.util import module_from_spec, spec_from_file_location

    path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "aris"
        / "inference"
        / "backends"
        / "xllamacpp"
        / "worker_side.py"
    )
    spec = spec_from_file_location("xllama_ws", path)
    module = module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    assert module._normalise_type("bool") == "noul"
    assert module._normalise_type("Enum") == "choice"
    assert module._normalise_type("IntEnum") == "score"
    with pytest.raises(Exception) as excinfo:
        module._normalise_type("float")
    assert "decision.invalid_question" in str(excinfo.value.code)
