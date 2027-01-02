"""报错文案四态（§4.27⑬）：off / raw / auto / custom。

覆盖：
- 四态格式化：off 空串、raw 原始报错脱敏、auto 五类摘要、custom 角色级 > 全局；
- raw 脱敏：密钥 / 路径 / traceback / 响应体一律抹掉；
- engine 失败路径按四态产出，off 不出现，已发首字占位则不补报错文案；
- settings 新键默认值（custom + help）与配置项元数据登记。
"""

from __future__ import annotations

import os

from aris.config_registry import load_all
from aris.core.connection.llm.config import LLMModel, LLMProvider, ProviderConfig
from aris.core.connection.llm.engine import LLMEngine
from aris.core.connection.llm.error_text import (
    auto_error_summary,
    format_llm_error,
    sanitize_raw_error,
)
from aris.core.connection.llm.errors import (
    AuthError,
    LLMError,
    LLMTimeoutError,
    NetworkError,
    QuotaError,
)
from aris.core.connection.llm.message import ApiFormat, ChatRequest, Message, MessageRole
from aris.i18n import t
from aris.infra.settings import Settings
from support.mock_llm_server import MockLLMServer

GLOBAL_TEXT = "<全局文案>"
ROLE_TEXT = "<角色文案>"


def _engine(
    server: MockLLMServer,
    *,
    mode: str = "custom",
    text: str = GLOBAL_TEXT,
    # 首字占位阈值默认给**很大**：这些用例测的是「失败后发什么文案」，
    # 占位一旦抢先触发就再也不会补报错文案（engine 保证一轮最多一条），
    # 测试就变成看机器快慢了。要测占位本身的用例显式传小值（见 test_stall_*）。
    stall: float = 3600.0,
    timeout: float = 5.0,
    provider_timeout: float = 2.0,
) -> LLMEngine:
    """直连 mock 的单模型引擎（报错四态参数可调）。"""
    os.environ["EP_API_KEY"] = "mock-key"
    model = LLMModel(id="m1", name="m1", request_name="m1")
    provider = LLMProvider(
        id="ep",
        name="EP",
        api_format=ApiFormat.CHAT,
        base_url=server.base_url("ep"),
        timeout=provider_timeout,
        models=[model],
    )
    return LLMEngine(
        ProviderConfig(providers=[provider], default_model="ep/m1"),
        timeout=timeout,
        first_token_stall=stall,
        error_mode=mode,
        error_text=text,
    )


def _request() -> ChatRequest:
    """单轮请求（模型引用固定 ep/m1）。"""
    return ChatRequest(
        model_id="ep/m1",
        messages=[Message(role=MessageRole.USER, content="hi")],
    )


def _all_fail(server: MockLLMServer, pid: str = "ep", model: str = "m1") -> None:
    """注册「两次 500」场景：可重试一次后耗尽，进入失败处理。"""
    from support.mock_llm_server import Scenario

    server.register(Scenario(errors=[500, 500], chunks=[]), pid=pid, model=model)


def _content(deltas) -> str:
    """拼接真实内容（不含首字占位）。"""
    return "".join(d.content for d in deltas if d.content and not d.stall)


# ---------- 纯格式化 ----------


def test_off_returns_empty() -> None:
    """off：不出现。"""
    assert format_llm_error("off", LLMError("x"), global_text=GLOBAL_TEXT) == ""


def test_custom_role_overrides_global() -> None:
    """custom：角色级非空 > 全局；角色级空 / 缺 = 全局。"""
    assert (
        format_llm_error("custom", LLMError("x"), global_text=GLOBAL_TEXT, role_text=ROLE_TEXT)
        == ROLE_TEXT
    )
    assert (
        format_llm_error("custom", LLMError("x"), global_text=GLOBAL_TEXT, role_text="  ")
        == GLOBAL_TEXT
    )
    assert format_llm_error("custom", LLMError("x"), global_text=GLOBAL_TEXT) == GLOBAL_TEXT


def test_auto_maps_five_categories() -> None:
    """auto：超时 / 鉴权 / 网络 / 配额 / 未知 各归一句摘要。"""
    assert auto_error_summary(LLMTimeoutError("t")) == t("llm.error.auto.timeout")
    assert auto_error_summary(AuthError("a")) == t("llm.error.auto.auth")
    assert auto_error_summary(NetworkError("n")) == t("llm.error.auto.network")
    assert auto_error_summary(QuotaError("q")) == t("llm.error.auto.quota")
    assert auto_error_summary(LLMError("x")) == t("llm.error.auto.unknown")


def test_raw_strips_secrets_paths_traceback_and_body() -> None:
    """raw：原始报错照发，但密钥 / 路径 / traceback / 响应体必须抹掉。"""
    error = RuntimeError(
        "调用失败 key=sk-abc123456789 Authorization: Bearer tok_998877 "
        "/home/morin/data/config/secrets.toml\n"
        "Traceback (most recent call last):\n"
        '  File "/x/aris/engine.py", line 42, in run\n'
        'response body: {"error": "leak"}'
    )
    text = sanitize_raw_error(error)
    assert "sk-abc123456789" not in text
    assert "tok_998877" not in text
    assert "/home/morin" not in text
    assert "Traceback" not in text
    assert "leak" not in text
    assert text


def test_raw_truncates_long_error() -> None:
    """raw：超长报错截断成一句，避免响应体刷屏。"""
    text = sanitize_raw_error(RuntimeError("x" * 5000))
    assert len(text) <= 300


# ---------- engine 失败路径 ----------


def test_engine_custom_uses_role_text(llm_server: MockLLMServer) -> None:
    """custom：按调用传入的角色级 error_text 优先于全局。"""
    _all_fail(llm_server)
    engine = _engine(llm_server, mode="custom")
    deltas = list(engine.stream_deltas(_request(), error_text=ROLE_TEXT))
    assert _content(deltas) == ROLE_TEXT


def test_engine_off_silent(llm_server: MockLLMServer) -> None:
    """off：失败时一个字符都不发。"""
    _all_fail(llm_server)
    engine = _engine(llm_server, mode="off")
    deltas = list(engine.stream_deltas(_request()))
    assert _content(deltas) == ""
    assert not any(d.stall for d in deltas)


def test_engine_auto_unknown_summary(llm_server: MockLLMServer) -> None:
    """auto：5xx 归到未知摘要，不暴露原始报错。"""
    _all_fail(llm_server)
    engine = _engine(llm_server, mode="auto")
    deltas = list(engine.stream_deltas(_request()))
    assert _content(deltas) == t("llm.error.auto.unknown")


def test_engine_raw_is_sanitized(llm_server: MockLLMServer) -> None:
    """raw：发了原始报错（含状态码），但不带路径 / 密钥。"""
    _all_fail(llm_server)
    engine = _engine(llm_server, mode="raw")
    text = _content(list(engine.stream_deltas(_request())))
    assert text
    assert "sk-" not in text
    assert "Traceback" not in text


def test_stall_uses_custom_text_and_not_duplicated(llm_server: MockLLMServer) -> None:
    """首字占位发 custom 文案；随后失败不再补第二条（单轮最多一条）。"""
    from support.mock_llm_server import Scenario

    llm_server.register(Scenario(first_delay=2.0, chunks=["太晚了"]), pid="ep", model="m1")
    engine = _engine(llm_server, mode="custom", stall=0.1, provider_timeout=0.3)
    deltas = list(engine.stream_deltas(_request(), error_text=ROLE_TEXT))
    stalls = [d for d in deltas if d.stall]
    assert len(stalls) == 1
    assert stalls[0].content == ROLE_TEXT
    # 失败文案不再补第二条（以 stall 为唯一提示）
    assert all(d.stall or not d.content for d in deltas)


def test_stall_silent_when_off(llm_server: MockLLMServer) -> None:
    """off：首字占位也不出现。"""
    from support.mock_llm_server import Scenario

    llm_server.register(Scenario(first_delay=2.0, chunks=["晚"]), pid="ep", model="m1")
    engine = _engine(llm_server, mode="off", stall=0.1, provider_timeout=0.3)
    deltas = list(engine.stream_deltas(_request()))
    assert not any(d.stall for d in deltas)


# ---------- 配置默认值与元数据 ----------


def test_settings_defaults() -> None:
    """默认 custom + help；旧 llm_error_message 已退役。"""
    settings = Settings()
    assert settings.llm_error_mode == "custom"
    assert settings.llm_error_text == "help"
    assert not hasattr(settings, "llm_error_message")


def test_config_items_registered() -> None:
    """配置项元数据登记 llm_error_mode / llm_error_text，不残留旧键。"""
    keys = {item.key for item in load_all()}
    assert "settings.llm_error_mode" in keys
    assert "settings.llm_error_text" in keys
    assert "settings.llm_error_message" not in keys
