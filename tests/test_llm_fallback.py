"""LLM fallback / 首字占位 全链路 mock 测试（无需真实 API key）。

本地跑流式 SSE mock 端点（support.mock_llm_server），构造多提供方配置直连，
验证 engine.py 各行为（S7 新口径：单链 fallback、不竞速、不粘滞）：

- 顶层 fallback：正常流、可重试错误重试一次、重试耗尽走 fallback、
  不可重试（401）直接走 fallback、中途已吐内容不切换
- 顶层 fallback_models 跨 provider 接管，degraded 标记
- 首字占位：超时无产出先吐 stall 提示语，真实内容照常到达
- 全灭错误处理、无候选、思考链、纯文本 stream()、工具调用
"""

from __future__ import annotations

import socket

from support.helpers import (
    ERROR_MSG,
    build_engine,
    make_chat_request,
    register,
)
from support.mock_llm_server import MockLLMServer, Scenario, tool_call_chunk


def test_happy(llm_server: MockLLMServer) -> None:
    """正常流：文本+完成事件，标记实际模型，不降级无占位。"""
    register(llm_server, "t1a", "m1")
    engine = build_engine(
        llm_server,
        [{"id": "t1a", "models": [{"id": "m1"}]}],
        first_token_stall=5.0,
    )
    deltas = list(engine.stream_deltas(make_chat_request("t1a/m1")))
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == "你好,Aris", repr(text)
    finishes = [d for d in deltas if d.finish_reason]
    assert len(finishes) == 1
    f = finishes[0]
    assert f.model_id == "t1a/m1", repr(f)
    assert not f.degraded
    assert not any(d.stall for d in deltas)


def test_stall(llm_server: MockLLMServer) -> None:
    """首字占位：超过阈值仍无产出先吐预设提示语，真实内容照常到达。"""
    register(llm_server, "t2a", "m1", first_delay=0.9)
    engine = build_engine(llm_server, [{"id": "t2a", "models": [{"id": "m1"}]}])
    deltas = list(engine.stream_deltas(make_chat_request("t2a/m1")))
    stalls = [d for d in deltas if d.stall]
    assert len(stalls) == 1, str(len(stalls))
    assert stalls and stalls[0].content == ERROR_MSG, repr(stalls[0].content if stalls else None)
    assert len(deltas) > 1 and deltas[0].stall, str(deltas)
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == "你好,Aris", repr(text)


def test_retry_success(llm_server: MockLLMServer) -> None:
    """可重试错误退避后同家重试成功。"""
    register(llm_server, "t3a", "m1", errors=[429])
    engine = build_engine(llm_server, [{"id": "t3a", "models": [{"id": "m1"}]}])
    deltas = list(engine.stream_deltas(make_chat_request("t3a/m1")))
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == "你好,Aris", repr(text)
    assert llm_server.request_count("t3a", "m1") == 2, str(llm_server.request_count("t3a", "m1"))


def test_fallback_chain(llm_server: MockLLMServer) -> None:
    """起点重试耗尽（500 两次）→ fallback_models 逐条接管。"""
    register(llm_server, "t4a", "m1", errors=[500, 500])
    register(llm_server, "t4b", "m1", chunks=["来自", "B"])
    engine = build_engine(
        llm_server,
        [
            {"id": "t4a", "models": [{"id": "m1"}]},
            {"id": "t4b", "models": [{"id": "m1"}]},
        ],
        fallback_models=["t4b/m1"],
    )
    deltas = list(engine.stream_deltas(make_chat_request("t4a/m1")))
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == "来自B", repr(text)
    assert llm_server.request_count("t4a", "m1") == 2, str(llm_server.request_count("t4a", "m1"))
    assert llm_server.request_count("t4b", "m1") == 1
    finishes = [d for d in deltas if d.finish_reason]
    assert finishes and finishes[0].degraded is True, repr(finishes[0] if finishes else None)


def test_auth_no_retry(llm_server: MockLLMServer) -> None:
    """不可重试错误（401）不重试直接走 fallback。"""
    register(llm_server, "t5a", "m1", errors=[401])
    register(llm_server, "t5b", "m1", chunks=["来自", "B"])
    engine = build_engine(
        llm_server,
        [
            {"id": "t5a", "models": [{"id": "m1"}]},
            {"id": "t5b", "models": [{"id": "m1"}]},
        ],
        fallback_models=["t5b/m1"],
    )
    deltas = list(engine.stream_deltas(make_chat_request("t5a/m1")))
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == "来自B", repr(text)
    assert llm_server.request_count("t5a", "m1") == 1, str(llm_server.request_count("t5a", "m1"))


def test_top_level_fallback_degraded(llm_server: MockLLMServer) -> None:
    """顶层 fallback_models 接管，finish 标记 degraded=True 与实际引用。"""
    register(llm_server, "t6a", "m1", errors=[500, 500])
    register(llm_server, "t6b", "m2", chunks=["这是", "降级模型"])
    engine = build_engine(
        llm_server,
        [
            {"id": "t6a", "models": [{"id": "m1"}]},
            {"id": "t6b", "models": [{"id": "m2"}]},
        ],
        fallback_models=["t6b/m2"],
    )
    deltas = list(engine.stream_deltas(make_chat_request("t6a/m1")))
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == "这是降级模型", repr(text)
    finishes = [d for d in deltas if d.finish_reason]
    f = finishes[0] if finishes else None
    assert f is not None and f.model_id == "t6b/m2", repr(f)
    assert f is not None and f.degraded, repr(f)


def test_all_fail(llm_server: MockLLMServer) -> None:
    """全灭：无 fallback → 错误处理返回预设提示语（不发完成事件）。"""
    register(llm_server, "t10a", "m1", errors=[500, 500])
    engine = build_engine(llm_server, [{"id": "t10a", "models": [{"id": "m1"}]}])
    deltas = list(engine.stream_deltas(make_chat_request("t10a/m1")))
    assert not any(d.finish_reason for d in deltas)
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == ERROR_MSG, repr(text)


def test_mid_stream_fail(llm_server: MockLLMServer) -> None:
    """中途已输出内容后失败：不再切换下家，直接错误处理。"""
    register(llm_server, "t11a", "m1", chunks=["说了一半"], chunk_delay=3.0)
    register(llm_server, "t11b", "m1", chunks=["不该到", "这里"])
    engine = build_engine(
        llm_server,
        [
            {"id": "t11a", "models": [{"id": "m1"}]},
            {"id": "t11b", "models": [{"id": "m1"}]},
        ],
        fallback_models=["t11b/m1"],
    )
    deltas = list(engine.stream_deltas(make_chat_request("t11a/m1")))
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert "说了一半" in text, repr(text)
    assert ERROR_MSG in text, repr(text)
    assert llm_server.request_count("t11b", "m1") == 0, str(llm_server.request_count("t11b", "m1"))
    assert not any(d.finish_reason for d in deltas)


def test_network_fallback(llm_server: MockLLMServer) -> None:
    """建连失败（连接拒绝）→ 重试耗尽走 fallback。"""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    dead_port = probe.getsockname()[1]
    probe.close()
    register(llm_server, "t12b", "m1", chunks=["网络", "兜底"])
    engine = build_engine(
        llm_server,
        [
            {
                "id": "t12a",
                "models": [{"id": "m1"}],
                "base_url": f"http://127.0.0.1:{dead_port}/prov/t12a",
            },
            {"id": "t12b", "models": [{"id": "m1"}]},
        ],
        fallback_models=["t12b/m1"],
    )
    deltas = list(engine.stream_deltas(make_chat_request("t12a/m1")))
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == "网络兜底", repr(text)
    assert llm_server.request_count("t12b", "m1") == 1, str(llm_server.request_count("t12b", "m1"))


def test_no_candidate(llm_server: MockLLMServer) -> None:
    """没有任何提供方支持该模型 → 错误处理。"""
    engine = build_engine(llm_server, [{"id": "t13a", "models": [{"id": "m1"}]}])
    deltas = list(engine.stream_deltas(make_chat_request("t13a/ghost")))
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == ERROR_MSG, repr(text)


def test_thinking(llm_server: MockLLMServer) -> None:
    """思考链增量透传。"""
    llm_server.register(
        Scenario(thinking=["思考", "过程"], chunks=["结论"], first_delay=0.1),
        pid="t15a",
        model="m1",
    )
    engine = build_engine(llm_server, [{"id": "t15a", "models": [{"id": "m1"}]}])
    deltas = list(engine.stream_deltas(make_chat_request("t15a/m1")))
    reasoning = "".join(d.reasoning for d in deltas)
    assert reasoning == "思考过程", repr(reasoning)
    text = "".join(d.content for d in deltas if d.content and not d.stall)
    assert text == "结论", repr(text)


def test_plain_stream(llm_server: MockLLMServer) -> None:
    """stream() 纯文本过滤：不泄漏 stall / 完成事件。"""
    register(llm_server, "t17a", "m1", first_delay=0.9)
    engine = build_engine(llm_server, [{"id": "t17a", "models": [{"id": "m1"}]}])
    text = "".join(engine.stream(make_chat_request("t17a/m1")))
    assert text == "你好,Aris", repr(text)


def test_tool_calls(llm_server: MockLLMServer) -> None:
    """工具调用流：分片拼装 + 完成事件带 tool_calls。"""
    llm_server.register(
        Scenario(
            tool_calls=[
                tool_call_chunk(0, "call_1", "get_time", '{"year":'),
                tool_call_chunk(0, "call_1", "get_time", "2026}"),
            ],
            finish_reason="tool_calls",
        ),
        pid="t18a",
        model="m1",
    )
    engine = build_engine(llm_server, [{"id": "t18a", "models": [{"id": "m1"}]}])
    deltas = list(engine.stream_deltas(make_chat_request("t18a/m1")))
    finishes = [d for d in deltas if d.finish_reason]
    assert len(finishes) == 1
    f = finishes[0]
    assert f.finish_reason == "tool_calls", repr(f.finish_reason)
    assert f.tool_calls and f.tool_calls[0].arguments == {"year": 2026}, repr(f.tool_calls)
    assert f.model_id == "t18a/m1", repr(f)
