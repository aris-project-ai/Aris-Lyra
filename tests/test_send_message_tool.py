"""`send_message` 进工具面 + ToolContext 接线（S9 接线回归）。

背景：`platforms/tools.py` 的 `build_tool_spec()` 之前除测试外没有任何调用点，
`platforms/__init__.py` 也没 provide `platforms.ai_tools` —— 工具从未进入工具面，
而 927 passed 照样绿。本文件钉死三条：

1. 工具真的在 registry 里可见（不是「代码写了」而是「模型能看到」）；
2. 轮次上下文从 ToolContext 来（cid / turn_id / trigger），不靠全局反查；
3. target 省略时的回溯链：本轮上次 → 最近显式 target → 本轮来源。
"""

from __future__ import annotations

from aris.core.tools import ToolContext
from aris.platforms.aliases import AliasBook
from aris.platforms.tools import SendGate, build_tool_spec
from aris.service.behavior.tools.platforms import ai_tools as bus_behavior_tools_platforms_ai_tools


class FakeManager:
    """只记发送调用，不连平台。"""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict]] = []

    def send(self, target: str, text: str, **kwargs) -> dict:
        self.sent.append((target, text, kwargs))
        return {"ok": True, "event_id": "$sent"}


def _book() -> AliasBook:
    book = AliasBook()
    book.register(
        account="main",
        account_display="主",
        chat_id="!r1:x",
        chat_type="group",
        manual_name="摸鱼群",
    )
    book.register(
        account="main",
        account_display="主",
        chat_id="!r2:x",
        chat_type="private",
        manual_name="小明",
    )
    return book


def _ctx(turn_id: str = "b1", alias: str = "Matrix·摸鱼群", event_id: str = "$e1") -> ToolContext:
    return ToolContext(
        cid="cid1",
        turn_id=turn_id,
        conversation="",
        trigger={
            "platform": "matrix",
            "account_id": "main",
            "chat_id": "!r1:x",
            "alias": alias,
            "event_id": event_id,
            "sender_label": "小明",
        },
    )


def _spec(manager: FakeManager, gate: SendGate | None = None):
    return build_tool_spec(
        manager=manager,
        gate=gate or SendGate(),
        book=_book(),
        account_id="main",
        cid="cid1",
    )


def test_send_message_is_declared_to_behavior() -> None:
    """`platforms.ai_tools` 必须存在且声明了 send_message（否则工具面看不到）。"""
    from aris.serve import assemble

    assemble()
    assert bus_behavior_tools_platforms_ai_tools.bound, "platforms 没有声明 ai_tools"
    specs = bus_behavior_tools_platforms_ai_tools()
    assert specs, "platforms.ai_tools 返回空"
    assert [s.name for s in specs] == ["send_message"]
    assert specs[0].needs_context, "send_message 必须需要轮次上下文"


def test_send_message_in_registry() -> None:
    """工具必须真的进 registry（模型可见），不只是声明存在。"""
    from aris.serve import assemble

    assemble()
    from aris.behavior.runtime import get_runtime

    names = get_runtime().registry.names()
    assert "send_message" in names, f"registry 里没有 send_message：{names}"


def test_target_required_in_schema() -> None:
    """schema 里 target 是必填（描述也写必填，双保险）。"""
    spec = _spec(FakeManager())
    assert "target" in spec.parameters["required"]
    assert "target" in spec.parameters["properties"]


def test_explicit_target_is_used_and_remembered() -> None:
    mgr = FakeManager()
    gate = SendGate()
    spec = _spec(mgr, gate)
    r = spec.fn(text="你好", target="Matrix·小明", _context=_ctx())
    assert r.ok
    assert mgr.sent[0][0] == "Matrix·小明"
    assert gate.recent_targets[0] == "Matrix·小明"


def test_omitted_target_falls_back_to_turn_source() -> None:
    """省略 target 且本轮没发过 → 回落本轮来源。"""
    mgr = FakeManager()
    spec = _spec(mgr)
    r = spec.fn(text="在的", _context=_ctx())
    assert r.ok
    assert mgr.sent[0][0] == "Matrix·摸鱼群"


def test_omitted_target_reuses_last_target_in_turn() -> None:
    """本轮先显式发到小明，第二条省略 target → 沿用小明。"""
    mgr = FakeManager()
    gate = SendGate()
    spec = _spec(mgr, gate)
    spec.fn(text="第一条", target="Matrix·小明", _context=_ctx())
    gate.last_sent_at = 0.0  # 模拟时间流逝，绕过 1 秒同目标护栏
    spec.fn(text="第二条", _context=_ctx())
    assert [t for t, _, _ in mgr.sent] == ["Matrix·小明", "Matrix·小明"]


def test_omitted_target_walks_back_across_turns() -> None:
    """跨轮：上上轮显式发过小明，本轮没发过且没写 target → 回溯到小明。"""
    mgr = FakeManager()
    gate = SendGate()
    spec = _spec(mgr, gate)
    spec.fn(text="第一轮", target="Matrix·小明", _context=_ctx(turn_id="b1"))
    # 第二轮：换了 turn_id，本轮还没发过任何消息
    spec.fn(text="第二轮", _context=_ctx(turn_id="b2"))
    assert [t for t, _, _ in mgr.sent] == ["Matrix·小明", "Matrix·小明"]


def test_turn_change_resets_count_not_history() -> None:
    """换轮只清本轮计数与 last_target，保留跨轮回溯表。"""
    gate = SendGate()
    gate.remember("Matrix·小明")
    gate.count = 3
    gate.last_target = "Matrix·摸鱼群"
    gate.turn_id = "b1"
    gate.sync_turn("b2")
    assert gate.count == 0
    assert gate.last_target is None
    assert gate.recent_targets == ["Matrix·小明"]


def test_limit_three_per_turn() -> None:
    mgr = FakeManager()
    gate = SendGate()
    spec = _spec(mgr, gate)
    for i in range(3):
        gate.last_sent_at = 0.0  # 模拟时间流逝，绕过 1 秒同目标护栏
        assert spec.fn(text=f"第{i}条", _context=_ctx()).ok
    r = spec.fn(text="第四条", _context=_ctx())
    assert not r.ok and "上限" in r.content


def test_quote_uses_trigger_event_id() -> None:
    """quote=true 引用的是本轮触发消息，不是随便从历史反查。"""
    mgr = FakeManager()
    spec = _spec(mgr)
    spec.fn(text="回你", quote=True, _context=_ctx(event_id="$trigger"))
    assert mgr.sent[0][2]["reply_to"] == "$trigger"


def test_quote_false_has_no_reply_to() -> None:
    mgr = FakeManager()
    spec = _spec(mgr)
    spec.fn(text="不回你", _context=_ctx())
    assert mgr.sent[0][2]["reply_to"] is None


def test_unknown_alias_lists_candidates() -> None:
    mgr = FakeManager()
    spec = _spec(mgr)
    r = spec.fn(text="喂", target="不存在的群", _context=_ctx())
    assert not r.ok
    assert "无法解析" in r.content
    assert "Matrix·摸鱼群" in r.content


def test_empty_text_rejected() -> None:
    mgr = FakeManager()
    spec = _spec(mgr)
    r = spec.fn(text="   ", _context=_ctx())
    assert not r.ok and "不能为空" in r.content


def test_no_target_and_no_source_errors() -> None:
    """无来源、无显式 target、无回溯 → 明确报错，不静默丢消息。"""
    mgr = FakeManager()
    spec = _spec(mgr)
    r = spec.fn(text="喂", _context=ToolContext(cid="cid1", turn_id="b9"))
    assert not r.ok
    assert "无可用发送目标" in r.content


def test_description_carries_platform_reply_contract() -> None:
    """平台入站回复须经本工具的引导写在工具定义里，WebChat 豁免。"""
    spec = _spec(FakeManager())
    assert "必须经本工具发出" in spec.description
    assert "WebChat" in spec.description
