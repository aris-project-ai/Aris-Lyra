"""思考档位（§4.3.1）：模型元信息、优先级解析与请求原样透传。

覆盖：
- providers.toml 的 thinking.efforts / off_supported / thinking_default（字符串口径）；
- 旧布尔 thinking_default 直接报配置错误（breaking change，不静默兼容）；
- 优先级：请求级 > 模型级 > 提供方默认；非思考模型忽略；off_supported=false 时 off 忽略；
- engine 把档位原样透传（reasoning_effort / off 关闭体）；
- 角色级 character.toml 的 thinking 可选字段与读取服务。
"""

from __future__ import annotations

import os

import pytest

from aris.character import CharacterStore, carrier
from aris.core.llm.config import (
    LLMModel,
    LLMProvider,
    ProviderConfig,
    ProviderConfigError,
    load_providers,
)
from aris.core.llm.engine import LLMEngine
from aris.core.llm.message import ApiFormat, ChatRequest, Message, MessageRole
from aris.core.llm.thinking import THINKING_OFF, resolve_thinking_level
from support.mock_llm_server import MockLLMServer


def _model(**kw) -> LLMModel:
    """测试用模型：默认带 reasoning 能力。"""
    base: dict = {"id": "m1", "name": "m1", "request_name": "m1"}
    base["capabilities"] = kw.pop("capabilities", ["reasoning"])
    base.update(kw)
    return LLMModel(**base)


def _engine(server: MockLLMServer, model: LLMModel) -> LLMEngine:
    """直连 mock 的最小引擎（单 provider 单模型）。"""
    os.environ["TP_API_KEY"] = "mock-key"
    provider = LLMProvider(
        id="tp",
        name="TP",
        api_format=ApiFormat.CHAT,
        base_url=server.base_url("tp"),
        api_key_env="TP_API_KEY",
        timeout=2.0,
        models=[model],
    )
    return LLMEngine(
        ProviderConfig(providers=[provider], default_model="tp/m1"),
        timeout=5.0,
        first_token_stall=5.0,
        error_mode="custom",
        error_text="<错误>",
    )


def _request(thinking: str | None = None) -> ChatRequest:
    """单轮请求（模型引用固定 tp/m1）。"""
    return ChatRequest(
        model_id="tp/m1",
        messages=[Message(role=MessageRole.USER, content="hi")],
        thinking=thinking,
    )


# ---------- 配置加载 ----------


def test_load_thinking_metadata(tmp_path) -> None:
    """嵌套 thinking 表解析成原样档位列表 + off_supported。"""
    path = tmp_path / "providers.toml"
    path.write_text(
        'default_model = "p1/m1"\n'
        "[[providers.provider]]\n"
        'id = "p1"\n'
        'name = "P"\n'
        'api_format = "openai_chat"\n'
        'base_url = "https://x/v1"\n'
        'api_key_env = "K"\n'
        "  [[providers.provider.models]]\n"
        '  id = "m1"\n'
        '  name = "m"\n'
        '  request_name = "m"\n'
        '  capabilities = ["reasoning"]\n'
        '  thinking_default = "high"\n'
        '  thinking = { efforts = ["low", "high", "max"], off_supported = true }\n'
    )
    cfg = load_providers(path)
    model = cfg.resolve("p1/m1")[1]
    assert model.thinking_default == "high"
    assert model.thinking_efforts == ["low", "high", "max"]
    assert model.thinking_off_supported is True


def test_load_rejects_bool_thinking_default(tmp_path) -> None:
    """旧布尔口径直接拒绝，并提示改成档位字符串。"""
    path = tmp_path / "providers.toml"
    path.write_text(
        'default_model = "p1/m1"\n'
        "[[providers.provider]]\n"
        'id = "p1"\n'
        'name = "P"\n'
        'api_format = "openai_chat"\n'
        'base_url = "https://x/v1"\n'
        'api_key_env = "K"\n'
        "  [[providers.provider.models]]\n"
        '  id = "m1"\n'
        '  name = "m"\n'
        '  request_name = "m"\n'
        "  thinking_default = false\n"
    )
    with pytest.raises(ProviderConfigError, match="档位字符串"):
        load_providers(path)


# ---------- 优先级解析 ----------


def test_resolve_priority_request_over_model() -> None:
    """请求级覆盖模型级。"""
    model = _model(thinking_default="low")
    assert resolve_thinking_level("max", model) == "max"


def test_resolve_falls_back_to_model_default() -> None:
    """请求级 None → 模型级 thinking_default。"""
    model = _model(thinking_default="low")
    assert resolve_thinking_level(None, model) == "low"
    assert resolve_thinking_level("", model) == "low"


def test_resolve_none_when_nothing_configured() -> None:
    """都没配 = 不传，跟提供方默认。"""
    assert resolve_thinking_level(None, _model()) is None


def test_resolve_ignores_non_reasoning_model() -> None:
    """非思考模型设了也忽略。"""
    model = _model(capabilities=["tools"], thinking_default="high")
    assert resolve_thinking_level("max", model) is None


def test_resolve_off_requires_support() -> None:
    """off 在 off_supported=false 时忽略；支持时原样保留。"""
    assert resolve_thinking_level(THINKING_OFF, _model()) is None
    supported = _model(thinking_off_supported=True)
    assert resolve_thinking_level(THINKING_OFF, supported) == THINKING_OFF


# ---------- engine 请求体透传 ----------


def test_engine_passes_level_verbatim(llm_server: MockLLMServer) -> None:
    """模型级档位原样进 reasoning_effort，不做映射。"""
    engine = _engine(llm_server, _model(thinking_default="high"))
    list(engine.stream_deltas(_request()))
    body = llm_server.last_body("tp", "m1")
    assert body.get("reasoning_effort") == "high"
    assert "thinking" not in body


def test_engine_request_level_overrides_model(llm_server: MockLLMServer) -> None:
    """请求级优先于模型级。"""
    engine = _engine(llm_server, _model(thinking_default="low"))
    list(engine.stream_deltas(_request("max")))
    assert llm_server.last_body("tp", "m1").get("reasoning_effort") == "max"


def test_engine_off_sends_disabled_body(llm_server: MockLLMServer) -> None:
    """off 且模型支持显式关闭 → 发关闭体，不发 reasoning_effort。"""
    engine = _engine(llm_server, _model(thinking_off_supported=True))
    list(engine.stream_deltas(_request(THINKING_OFF)))
    body = llm_server.last_body("tp", "m1")
    assert body.get("thinking") == {"type": "disabled"}
    assert "reasoning_effort" not in body


def test_engine_off_ignored_when_unsupported(llm_server: MockLLMServer) -> None:
    """off 但模型不支持显式关闭 → 不传思考字段。"""
    engine = _engine(llm_server, _model())
    list(engine.stream_deltas(_request(THINKING_OFF)))
    body = llm_server.last_body("tp", "m1")
    assert "thinking" not in body
    assert "reasoning_effort" not in body


def test_engine_ignores_thinking_for_non_reasoning_model(llm_server: MockLLMServer) -> None:
    """非思考模型请求级设了也不发。"""
    engine = _engine(llm_server, _model(capabilities=["tools"]))
    list(engine.stream_deltas(_request("max")))
    body = llm_server.last_body("tp", "m1")
    assert "thinking" not in body
    assert "reasoning_effort" not in body


# ---------- 角色级 ----------


@pytest.fixture
def store(tmp_path, monkeypatch) -> CharacterStore:
    """进程级角色仓库指向临时目录。"""
    instance = CharacterStore(tmp_path / "characters")
    monkeypatch.setattr(carrier, "_store", instance)
    return instance


def test_character_thinking_and_error_text_roundtrip(store: CharacterStore) -> None:
    """可选字段只在显式给出时写入，并能读回。"""
    created = store.create(
        cid="aaa",
        fields={"thinking": "high", "error_text": "出错了，稍后再试"},
    )
    assert created.thinking == "high"
    assert created.error_text == "出错了，稍后再试"
    assert store.thinking("aaa") == "high"
    assert store.error_text("aaa") == "出错了，稍后再试"
    text = (store.root / "aaa" / carrier.CHARACTER_FILE).read_text("utf-8")
    assert "thinking = " in text
    assert "error_text = " in text


def test_character_optional_fields_absent_by_default(store: CharacterStore) -> None:
    """缺省不写可选键，读回为 None（= 不覆盖）。"""
    created = store.create(cid="bbb")
    assert created.thinking is None
    assert created.error_text is None
    text = (store.root / "bbb" / carrier.CHARACTER_FILE).read_text("utf-8")
    assert "thinking" not in text
    assert "error_text" not in text
