"""S11.2 T1：决策门控包装（阈值判定 / 重试 1 次 / 降级语义）。"""

from __future__ import annotations

from typing import Any

import pytest

from aris.core.connection.decision import DecisionAnswer, DecisionQuestion
from aris.core.connection.decision.conf import DecisionConfig, DecisionMode
from aris.core.connection.decision.gate import autorun_question, decide_bool, gate_question
from aris.core.connection.llm.errors import AuthError, LLMTimeoutError, NetworkError

PROVIDERS = object()  # 门控包装不解析它，fake decide 直接忽略


def _noul(value: float | None) -> DecisionAnswer:
    return DecisionAnswer(qid="respond", qtype="noul", value=value)


def _question() -> DecisionQuestion:
    return DecisionQuestion(qid="respond", qtype="noul", instructions="说吗？")


def _dedicated(**overrides: object) -> DecisionConfig:
    config = DecisionConfig()
    config.mode = DecisionMode.DEDICATED
    config.model = "stub/decision"
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


def _patch_decide(monkeypatch: pytest.MonkeyPatch, outcomes: list[Any]) -> list[dict]:
    """把 decide 换成按序弹出结果的假实现；outcomes 元素为异常或 answers dict。"""
    calls: list[dict] = []

    def fake(providers, model_ref, *, state, questions, timeout_s):
        calls.append({"model": model_ref, "state": state, "timeout_s": timeout_s})
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr("aris.core.connection.decision.gate.decide", fake)
    monkeypatch.setattr("aris.core.connection.decision.gate.time.sleep", lambda _s: None)
    return calls


def test_config_defaults() -> None:
    """契约默认值：mode=off / timeout 120 / 环形缓冲 20 / 攒批 2s·8 条 / 节流 5s·6 次。"""
    config = DecisionConfig()
    assert config.mode is DecisionMode.OFF
    assert config.model == ""
    assert config.timeout_seconds == 120.0
    assert config.answer_threshold == 0.7
    assert config.confidence_threshold == 0.7
    assert config.history_size == 20
    assert config.batch_window == 2.0
    assert config.batch_max == 8
    assert config.min_interval == 5.0
    assert config.max_per_minute == 6
    assert config.persona_max_chars == 0


def test_mode_off_degrades_even_with_model(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_decide(monkeypatch, [])
    verdict = decide_bool(PROVIDERS, DecisionConfig(), state="s", question=_question())
    assert verdict.degraded and verdict.reason == "mode_off"


def test_no_model_degrades(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_decide(monkeypatch, [])
    config = _dedicated()
    config.model = ""
    verdict = decide_bool(PROVIDERS, config, state="s", question=_question())
    assert verdict.degraded and verdict.reason == "no_model"


def test_allow_and_deny_are_real_verdicts(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _dedicated()
    mp = _patch_decide(monkeypatch, [{"respond": _noul(0.9)}, {"respond": _noul(0.3)}])
    verdict = decide_bool(PROVIDERS, config, state="s", question=_question())
    assert not verdict.degraded and verdict.allowed and verdict.value == 0.9
    verdict = decide_bool(PROVIDERS, config, state="s", question=_question())
    assert not verdict.degraded and not verdict.allowed and verdict.reason == "deny"
    assert len(mp) == 2


def test_threshold_boundary_inclusive(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _dedicated(answer_threshold=0.7)
    _patch_decide(monkeypatch, [{"respond": _noul(0.7)}])
    verdict = decide_bool(PROVIDERS, config, state="s", question=_question())
    assert verdict.allowed


def test_retryable_error_retried_once_then_success(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _dedicated()
    calls = _patch_decide(
        monkeypatch,
        [LLMTimeoutError("超时", provider_id="stub"), {"respond": _noul(0.8)}],
    )
    verdict = decide_bool(PROVIDERS, config, state="s", question=_question())
    assert verdict.allowed and len(calls) == 2


def test_retryable_error_exhausted_degrades(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _dedicated()
    calls = _patch_decide(
        monkeypatch,
        [NetworkError("断", provider_id="stub"), NetworkError("再断", provider_id="stub")],
    )
    verdict = decide_bool(PROVIDERS, config, state="s", question=_question())
    assert verdict.degraded and verdict.reason == "error:NetworkError" and len(calls) == 2


def test_non_retryable_error_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _dedicated()
    calls = _patch_decide(monkeypatch, [AuthError("鉴权失败", provider_id="stub")])
    verdict = decide_bool(PROVIDERS, config, state="s", question=_question())
    assert verdict.degraded and verdict.reason == "error:AuthError" and len(calls) == 1


def test_missing_answer_degrades(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _dedicated()
    _patch_decide(monkeypatch, [{}])
    verdict = decide_bool(PROVIDERS, config, state="s", question=_question())
    assert verdict.degraded and verdict.reason == "invalid_answer"


def test_timeout_and_state_reach_decide(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _dedicated(timeout_seconds=33.0)
    calls = _patch_decide(monkeypatch, [{"respond": _noul(0.9)}])
    decide_bool(PROVIDERS, config, state={"persona": "x"}, question=_question())
    assert calls[0]["model"] == "stub/decision"
    assert calls[0]["state"] == {"persona": "x"}
    assert calls[0]["timeout_s"] == 33.0


def test_question_templates_come_from_config() -> None:
    config = DecisionConfig()
    gate = gate_question(config)
    assert gate.qid == "respond" and gate.qtype == "noul"
    assert gate.instructions == config.gate_instructions
    assert gate.criteria == {
        "true": config.gate_criteria_true,
        "false": config.gate_criteria_false,
    }
    autorun = autorun_question(config)
    assert autorun.qid == "execute"
    assert autorun.instructions == config.autorun_instructions
