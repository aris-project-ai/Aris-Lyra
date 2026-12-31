"""T10.5：平台 /#model 列表与序号 / provider/model 切换。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from aris.platforms import commands as plat_cmds


class _Providers:
    def __init__(self, refs: list[str]) -> None:
        self.chat_refs = refs
        self.default_model = refs[0]

    def chat_models(self) -> list[str]:
        return list(self.chat_refs)

    def all_model_refs(self) -> list[str]:
        return list(self.chat_refs)

    @property
    def providers(self) -> list:
        return [SimpleNamespace(id=ref.split("/", 1)[0], origin="local") for ref in self.chat_refs]


class _Session:
    def __init__(self, refs: list[str]) -> None:
        self.engine = SimpleNamespace(providers=_Providers(refs))
        self.model_id = refs[0]
        self.switched: list[str] = []

    def set_model(self, ref: str) -> str:
        self.switched.append(ref)
        self.model_id = ref
        return "已切换模型：" + ref


@pytest.fixture
def _session(monkeypatch: pytest.MonkeyPatch) -> _Session:
    sess = _Session(["deepseek/deepseek-flash", "local/qwen"])
    monkeypatch.setattr("aris.chat.submit._session_for", lambda cid: sess)
    return sess


def test_model_list_has_index_reachability_and_markers(_session: _Session) -> None:
    text = plat_cmds.dispatch_platform_command("cid1", "model")
    assert "1. ✅ deepseek/deepseek-flash" in text
    assert "2. ✅ local/qwen" in text
    assert "[默认]" in text and "[当前]" in text


def test_model_switch_by_index_and_ref(_session: _Session) -> None:
    assert "已切换模型：local/qwen" in plat_cmds.dispatch_platform_command("cid1", "model", "2")
    assert "local/qwen [当前]" in plat_cmds.dispatch_platform_command("cid1", "model")
    assert "已切换模型：deepseek/deepseek-flash" in plat_cmds.dispatch_platform_command(
        "cid1", "model", "deepseek/deepseek-flash"
    )
    assert _session.switched == ["local/qwen", "deepseek/deepseek-flash"]


def test_model_switch_invalid_args(_session: _Session) -> None:
    assert "超出范围" in plat_cmds.dispatch_platform_command("cid1", "model", "9")
    assert "provider/model" in plat_cmds.dispatch_platform_command("cid1", "model", "nope")
    assert "provider/model" in plat_cmds.dispatch_platform_command("cid1", "model", "x/y")
    assert not _session.switched


def test_model_list_marks_missing_key_unreachable(
    monkeypatch: pytest.MonkeyPatch, _session: _Session
) -> None:
    monkeypatch.setattr("aris.chat.submit._reachable", lambda provider: provider.id == "local")
    text = plat_cmds.dispatch_platform_command("cid1", "model")
    assert "1. ❌ deepseek/deepseek-flash" in text
    assert "2. ✅ local/qwen" in text
