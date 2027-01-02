"""C 类：compact 摘要调用（真模型）。

运行：ARIS_LIVE=1 uv run pytest tests/live/test_compact_summary.py -m live -q

只验「模型基础能力 + 我们的提示词」：能产出非空的五节式摘要，
不验文风与「像不像」。
"""

from __future__ import annotations

import pytest

from aris.core.connection.llm.message import ChatRequest, Message, MessageRole
from support.live import live_model


@pytest.mark.live
def test_summary_prompt_produces_sections() -> None:
    from aris.chat.compact import summary_request
    from aris.core.connection.llm.config import load_providers
    from aris.core.connection.llm.transport import stream_chat
    from aris.infra.settings import get_settings

    segment = [
        Message(role=MessageRole.USER, content="老张：周六有空吗？一起去打游戏吧。"),
        Message(role=MessageRole.ASSISTANT, content="好啊，那就周六晚上八点，老地方见。"),
        Message(role=MessageRole.USER, content="对了，我下周三要搬家，帮我记一下。"),
    ]
    messages = summary_request("你是 Aris。", segment, previous_summary="之前约过看电影。")
    providers = load_providers(get_settings().llm_providers_file)
    ref = live_model()
    pid = ref.split("/", 1)[0]
    provider = next(p for p in providers.providers if p.id == pid)
    request = ChatRequest(
        model_id=ref,
        messages=messages,
        # 维护调用不需要思考；"none" 原样透传为 reasoning_effort=none
        thinking="none",
        max_tokens=500,
    )
    text = ""
    for delta in stream_chat(provider, request, timeout=300):
        text += delta.content or ""
    assert text.strip(), "摘要为空（契约里空输出 = 失败）"
    headers = [
        "这段时间发生了什么",
        "对方近况与状态",
        "约定与承诺",
        "关系与情绪变化",
        "未完成的事",
    ]
    hit = [name for name in headers if name in text]
    assert len(hit) >= 2, f"五节式结构基本没出来：{text[:200]!r}"
