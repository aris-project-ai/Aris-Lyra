"""S10 T10：阈值 compact（判定 / 切分 / 摘要请求 / 超长分类 / usage / 编排）。

守的契约（`MEMORY.md` §8，S10 §4.21）：

- 实际阈值 = min(配置阈值, 上下文上限 − 输出预留)，不得等于上限；
- 两档 / 单档目标；尾部按对话消息保留；
- 摘要是滚动合并（上次摘要单独取出、不重复压缩）；
- 400 / 413 且内容像超长 → `ContextOverflowError`（上层压缩重试），其它 400 仍是普通错误；
- usage 是上下文大小的第一手，字符估算只补增量。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from aris.chat.compact import (
    SUMMARY_PREFIX,
    decide,
    fallback_ratios,
    split_history,
    summary_instruction,
    summary_request,
)
from aris.chat.compact_conf import CompactConfig, effective_threshold
from aris.core.connection.llm import Message, MessageRole
from aris.core.connection.llm.errors import ContextOverflowError, LLMError, classify_http_status

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


# ---------------------------------------------------------------- 阈值


def test_effective_threshold_never_equals_limit() -> None:
    cfg = CompactConfig()
    threshold = effective_threshold(cfg, context_limit=10_000, max_output_reserve=8_192)
    assert threshold == 1_808  # min(236000, 10000-8192)
    assert threshold < 10_000
    # 配置阈值比上限还大时也退到留出输出的位置
    assert effective_threshold(cfg, context_limit=1_000, max_output_reserve=8_192) == 1


def test_decide_two_tier_and_ratio() -> None:
    cfg = CompactConfig()
    below = decide(context_tokens=100, context_limit=100_000, config=cfg, reserve=1_000)
    assert below.should is False
    big = decide(context_tokens=99_500, context_limit=100_000, config=cfg, reserve=1_000)
    assert big.should is True
    assert big.threshold == 99_000
    # 超过 large_context_threshold（默认 236000）才用 large_context_target；
    # 这里上限只有 100k，走小窗口档
    assert big.target == int(99_500 * cfg.small_context_ratio)

    huge = decide(context_tokens=300_000, context_limit=1_000_000, config=cfg, reserve=1_000)
    assert huge.target == cfg.large_context_target

    ratio_cfg = CompactConfig(mode="ratio")
    ratio = decide(context_tokens=900, context_limit=1_000, config=ratio_cfg, reserve=1)
    assert ratio.should is True
    assert ratio.target == int(900 * ratio_cfg.ratio)


def test_decide_unknown_limit_does_not_compress() -> None:
    decision = decide(context_tokens=10**9, context_limit=None, config=CompactConfig(), reserve=0)
    assert decision.should is False


def test_fallback_ratios() -> None:
    assert fallback_ratios() == (0.85, 0.70, 0.50, 0.35)


# ---------------------------------------------------------------- 切分与请求


def _history() -> list[Message]:
    return [
        Message(role=MessageRole.SYSTEM, content="人设"),
        Message(role=MessageRole.USER, content=SUMMARY_PREFIX + "上次摘要"),
        Message(role=MessageRole.USER, content="第一句"),
        Message(role=MessageRole.ASSISTANT, content="第一答"),
        Message(role=MessageRole.USER, content="第二句"),
        Message(role=MessageRole.ASSISTANT, content="第二答"),
    ]


def test_split_history_keeps_tail_and_extracts_summary() -> None:
    stamps = [
        None,
        NOW - timedelta(minutes=5),
        NOW - timedelta(minutes=4),
        NOW - timedelta(minutes=3),
        NOW - timedelta(minutes=2),
        NOW - timedelta(minutes=1),
    ]
    seqs = [None, 1, 2, 3, 4, 5]
    split = split_history(_history(), tail_messages=2, stamps=stamps, seqs=seqs)
    assert split.previous_summary == "上次摘要"
    assert [m.content for m in split.segment] == ["第一句", "第一答"]
    assert split.segment_seqs == [2, 3]
    assert [m.content for m in split.tail] == ["第二句", "第二答"]
    assert split.tail_seqs == [4, 5]
    assert split.tail_stamps[-1] == NOW - timedelta(minutes=1)


def test_summary_request_keeps_prefix_and_appends_instruction() -> None:
    split = split_history(_history(), tail_messages=2)
    request = summary_request("人设", split.segment, previous_summary=split.previous_summary)
    assert request[0].role is MessageRole.SYSTEM
    # 段原文原样保留（缓存前缀），指令在最后
    assert [m.content for m in request[1:-1]] == ["第一句", "第一答"]
    assert request[-1].role is MessageRole.USER
    assert "合并要求" in request[-1].content  # 有上次摘要才出现的合并段
    assert "合并要求" not in summary_instruction(has_previous=False)


# ---------------------------------------------------------------- 超长分类与 usage


def test_context_overflow_classification() -> None:
    assert isinstance(
        classify_http_status(400, "p", "maximum context length is 128000 tokens"),
        ContextOverflowError,
    )
    assert isinstance(
        classify_http_status(413, "p", "request too large for model"), ContextOverflowError
    )
    assert isinstance(classify_http_status(400, "p", "invalid parameter: temperature"), LLMError)
    assert not isinstance(
        classify_http_status(400, "p", "invalid parameter: temperature"), ContextOverflowError
    )
    assert isinstance(classify_http_status(401, "p", ""), LLMError)


def test_usage_dict_maps_sdk_object_and_sse_dict() -> None:
    from aris.core.connection.llm.transport import _usage_dict

    sdk = SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15)
    assert _usage_dict(sdk) == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert _usage_dict({"prompt_tokens": 3, "completion_tokens": 2}) == {
        "prompt_tokens": 3,
        "completion_tokens": 2,
        "total_tokens": 5,
    }


def test_openai_chat_body_requests_usage_on_stream() -> None:
    from aris.core.connection.llm import ChatRequest
    from aris.core.connection.llm.formatters import to_openai_chat_body

    streamed = to_openai_chat_body(
        ChatRequest(
            model_id="p/m", messages=[Message(role=MessageRole.USER, content="hi")], stream=True
        ),
        "m",
    )
    assert streamed["stream_options"] == {"include_usage": True}
    plain = to_openai_chat_body(
        ChatRequest(
            model_id="p/m", messages=[Message(role=MessageRole.USER, content="hi")], stream=False
        ),
        "m",
    )
    assert "stream_options" not in plain


# ---------------------------------------------------------------- 编排


def _bare_session(history: list[Message], seqs: list[int | None]):
    """不构造完整会话，只给 compact 编排需要的状态（避开 PG / 引擎）。"""
    from aris.chat.session import ChatSession

    session = ChatSession.__new__(ChatSession)
    session.history = history
    session._history_stamps = [None] * len(history)
    session._history_seqs = seqs
    session._next_seq = 100
    session._session_pg_ok = False
    session._session = None
    session._last_usage = None
    session._usage_at = 0
    session.cid = "c1"
    session.model_id = "m1"
    session._system_prompt = "人设"
    session._context_limit = lambda: 1_000  # type: ignore[method-assign]
    session._extract_for_compact = lambda split: None  # type: ignore[method-assign]
    session._summarize = lambda segment, previous, target: "合并后的摘要"  # type: ignore[method-assign]
    session._persist_compact = lambda summary, **kw: None  # type: ignore[method-assign]
    return session


def test_compact_rebuilds_history_and_keeps_tail(monkeypatch) -> None:
    from aris.chat import session as session_module

    monkeypatch.setattr(
        session_module, "get_compact_config", lambda: CompactConfig(tail_messages=2)
    )
    history = _history()
    seqs: list[int | None] = [None, 1, 2, 3, 4, 5]
    session = _bare_session(history, seqs)
    assert session._compact(target=500) is True
    assert session.history[0].content == "人设"
    assert session.history[1].content.startswith(SUMMARY_PREFIX)
    assert [m.content for m in session.history[2:]] == ["第二句", "第二答"]
    assert session._history_seqs[1] == 100  # 摘要行占一个新 seq
    assert session._next_seq == 101


def test_context_tokens_prefers_usage_then_estimates_increment() -> None:
    from aris.chat.session import estimate_tokens

    session = _bare_session(_history()[:3], [None, 1, 2])
    session._last_usage = {"prompt_tokens": 1000, "total_tokens": 1000}
    session._usage_at = 2
    extra = estimate_tokens(session.history[2].content or "")
    assert session._context_tokens() == 1000 + extra
    # usage 对应的位置比 history 还长（压缩过）→ 整段重新估算
    session._usage_at = 99
    assert session._context_tokens() == sum(
        estimate_tokens(m.content or "") for m in session.history
    )
