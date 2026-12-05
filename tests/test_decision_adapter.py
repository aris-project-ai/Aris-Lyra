"""T5 决策适配器测试：归一化 / 协议格式 / 错误降级（不需要真模型）。"""

from __future__ import annotations

import pytest

from aris.core.llm.config import LLMModel, LLMProvider, ProviderConfig
from aris.core.llm.decision import DecisionError, DecisionQuestion, decide


def _make_providers(api_format: str = "systemone") -> ProviderConfig:
    provider = LLMProvider(
        id="dec",
        name="Decision Provider",
        api_format=__import__("aris.core.llm.message", fromlist=["ApiFormat"]).ApiFormat(
            api_format
        ),
        base_url="https://api.example.com",
        api_key_env="DECISION_API_KEY",
        models=[
            LLMModel(
                id="d1",
                name="Decision Model",
                request_name="decision-model-v1",
                model_kind="decision",
            ),
        ],
    )
    return ProviderConfig(
        default_model="dec/d1",
        providers=[provider],
    )


def _questions() -> list[DecisionQuestion]:
    return [
        DecisionQuestion(qid="should_reply", qtype="noul", instructions="该不该回复？"),
        DecisionQuestion(
            qid="tone",
            qtype="choice",
            instructions="语气？",
            criteria={"calm": "平静", "angry": "愤怒"},
        ),
    ]


def test_decision_question_types() -> None:
    qs = _questions()
    assert qs[0].qtype == "noul"
    assert qs[1].qtype == "choice"
    assert qs[1].criteria == {"calm": "平静", "angry": "愤怒"}


def test_decision_answer_normalization() -> None:
    from aris.core.llm.decision import DecisionAnswer

    a = DecisionAnswer(qid="test", qtype="noul", value=0.98)
    assert a.value == 0.98
    b = DecisionAnswer(qid="test", qtype="choice", value="calm", confidence=0.7)
    assert b.value == "calm" and b.confidence == 0.7
    c = DecisionAnswer(qid="test", qtype="score", score=1.7)
    assert c.score == 1.7


def test_decide_requires_decision_provider() -> None:
    """非决策 provider 的 api_format → DecisionError。"""
    providers = _make_providers("openai_chat")
    with pytest.raises(DecisionError):
        decide(providers, model_ref="dec/d1", state="test", questions=_questions())


def test_decide_no_model_ref() -> None:
    """resolve 失败 → DecisionError。"""
    providers = _make_providers()
    with pytest.raises(DecisionError):
        decide(providers, model_ref="dec/nonexistent", state="test", questions=_questions())


def test_local_decision_not_wired() -> None:
    """本地决策 IPC 接线待 S5 T10 spike → 当前抛 DecisionError。"""
    providers = _make_providers("local")
    providers.providers[0].origin = "local"
    with pytest.raises(DecisionError):
        decide(providers, model_ref="dec/d1", state="test", questions=_questions())
