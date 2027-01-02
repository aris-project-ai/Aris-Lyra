"""C 类：思考档位（§4.3.1）在真模型上的行为。"""

from __future__ import annotations

import pytest

from aris.core.connection.llm.message import ChatRequest, Message, MessageRole
from aris.core.connection.llm.transport import stream_chat
from support.live import live_model


def _provider_and_request(thinking: str | None):
    from aris.core.connection.llm.config import load_providers
    from aris.infra.settings import get_settings

    providers = load_providers(get_settings().llm_providers_file)
    ref = live_model()
    pid = ref.split("/", 1)[0]
    provider = next(p for p in providers.providers if p.id == pid)
    request = ChatRequest(
        model_id=ref,
        messages=[Message(role=MessageRole.USER, content="1+1 等于几？只回答数字。")],
        thinking=thinking,
    )
    return provider, request


@pytest.mark.live
def test_thinking_off_is_accepted() -> None:
    """off 档位：模型仍能正常回答（不该因为缺思考字段而报错）。"""
    provider, request = _provider_and_request("off")
    text = ""
    for delta in stream_chat(provider, request, timeout=300):
        text += delta.content or ""
    assert text.strip(), "off 档位下模型没有产出文本"


@pytest.mark.live
def test_thinking_level_passthrough() -> None:
    """档位字符串原样透传：模型不报错即说明我们的请求体合法。"""
    provider, request = _provider_and_request("high")
    text = ""
    for delta in stream_chat(provider, request, timeout=300):
        text += delta.content or ""
    assert text.strip(), "high 档位下模型没有产出文本"


@pytest.mark.live
def test_thinking_none_uses_provider_default() -> None:
    """None = 不传该字段，交给提供方默认。"""
    provider, request = _provider_and_request(None)
    text = ""
    for delta in stream_chat(provider, request, timeout=300):
        text += delta.content or ""
    assert text.strip()
