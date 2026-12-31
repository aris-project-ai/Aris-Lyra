"""上层（loop / session）与 engine 的集成测试（复用 support.mock_llm_server）。

验证：
- loop.iter_events：STALL 事件独立产出、不并入最终回答；DONE 携带 model_id
- 顶层 fallback：起点故障 → fallback_models 接管 → degraded 标记；不粘滞
- session：stall / degraded 回调可达
"""

from __future__ import annotations

from aris.behavior import LoopEventType
from aris.chat.session import ChatSession
from support.helpers import (
    ERROR_MSG,
    build_engine,
    events_of,
    make_loop,
    register,
    user_messages,
)
from support.mock_llm_server import MockLLMServer


def test_loop_stall(llm_server: MockLLMServer) -> None:
    """首字慢：STALL 事件独立产出，不并入最终回答内容。"""
    register(llm_server, "u1a", "m1", first_delay=0.9)
    engine = build_engine(llm_server, [{"id": "u1a", "models": [{"id": "m1"}]}])
    loop = make_loop(engine)
    evs = events_of(loop, user_messages("u1a/m1"))
    stalls = [e for e in evs if e.type == LoopEventType.STALL]
    assert len(stalls) == 1, str(len(stalls))
    assert stalls and stalls[0].content == ERROR_MSG, repr(stalls[0].content if stalls else None)
    done = next(e for e in evs if e.type == LoopEventType.DONE)
    assert ERROR_MSG not in done.content, repr(done.content)
    assert done.content == "你好,Aris", repr(done.content)
    assert done.model_id == "u1a/m1", repr(done.model_id)
    assert not done.degraded


def test_session_fallback_chain(llm_server: MockLLMServer) -> None:
    """顶层 fallback：起点故障 → fallback_models 接管 → 不粘滞。"""
    register(llm_server, "u4a", "m1", errors=[500, 500])
    register(llm_server, "u4b", "m2", chunks=["降级回答"])
    engine = build_engine(
        llm_server,
        [
            {"id": "u4a", "models": [{"id": "m1"}]},
            {"id": "u4b", "models": [{"id": "m2"}]},
        ],
        fallback_models=["u4b/m2"],
    )
    s = ChatSession(engine, model_id="u4a/m1", tools_enabled=False)

    # 第 1 轮：起点故障 → fallback 接管
    texts1 = list(s.ask("hi"))
    assert "".join(texts1) == "降级回答", repr("".join(texts1))

    # 第 2 轮：起点恢复 → 不粘滞，直接用起点回答
    register(llm_server, "u4a", "m1", first_delay=0.05, chunks=["主模型回复"])
    texts2 = list(s.ask("hi2"))
    assert "".join(texts2) == "主模型回复", repr("".join(texts2))

    # 第 3 轮：再度故障 → 又走 fallback
    register(llm_server, "u4a", "m1", errors=[500, 500])
    texts3 = list(s.ask("hi3"))
    assert "".join(texts3) == "降级回答", repr("".join(texts3))


def test_session_stall_cb(llm_server: MockLLMServer) -> None:
    """stall 回调可达；回答文本不受占位污染。"""
    register(llm_server, "u5a", "m1", first_delay=0.9)
    engine = build_engine(llm_server, [{"id": "u5a", "models": [{"id": "m1"}]}])
    s = ChatSession(engine, model_id="u5a/m1", tools_enabled=False)
    stalls: list[str] = []
    texts = list(s.ask("hi", on_stall=stalls.append))
    reply = "".join(texts)
    assert len(stalls) == 1, str(len(stalls))
    assert stalls and stalls[0] == ERROR_MSG, repr(stalls)
    assert ERROR_MSG not in reply, repr(reply)


def test_session_degraded_cb(llm_server: MockLLMServer) -> None:
    """fallback 条目成功时 degraded 回调携带实际生效模型引用。"""
    register(llm_server, "u6a", "m1", errors=[500, 500])
    register(llm_server, "u6b", "m2", chunks=["降级回答"])
    engine = build_engine(
        llm_server,
        [
            {"id": "u6a", "models": [{"id": "m1"}]},
            {"id": "u6b", "models": [{"id": "m2"}]},
        ],
        fallback_models=["u6b/m2"],
    )
    s = ChatSession(engine, model_id="u6a/m1", tools_enabled=False)
    degraded: list[str] = []
    list(s.ask("hi", on_degraded=degraded.append))
    assert degraded == ["u6b/m2"], repr(degraded)


def test_session_no_deg_no_cb(llm_server: MockLLMServer) -> None:
    """起点健康时不触发降级回调。"""
    register(llm_server, "u7a", "m1", chunks=["正常回答"])
    engine = build_engine(llm_server, [{"id": "u7a", "models": [{"id": "m1"}]}])
    s = ChatSession(engine, model_id="u7a/m1", tools_enabled=False)
    degraded: list[str] = []
    texts = list(s.ask("hi", on_degraded=degraded.append))
    assert "".join(texts) == "正常回答", repr("".join(texts))
    assert degraded == [], repr(degraded)
