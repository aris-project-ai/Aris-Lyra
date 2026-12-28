"""S10 T16：角色系统（`<data>/characters/<cid>/`）。

覆盖：

- 两文件布局（`prompt.md` + `character.toml`），两个角色人设不串；
- cid 校验（正则、`.`/`..`、大小写不敏感查重）；
- 创建 / 改名 / 改人设 / 软删除 / 恢复 / 彻底删除；
- 默认角色只在首次播种，删光后不复活（持久标记）；
- 平台绑定由 platforms 配置现算（A 方案）；
- 每角色模型绑定，ChatSession 用它且 `/#model` 持久；
- 旧格式给出明确错误，不静默。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import aris.character  # noqa: F401  确保 character.* 服务已注册
from aris.character import CharacterStore, carrier
from aris.chat import ChatSession
from aris.core.bus.character import create as bus_character_create
from aris.core.bus.character import delete as bus_character_delete
from aris.core.bus.character import list as bus_character_list
from aris.core.bus.character import restore as bus_character_restore
from aris.core.bus.character import system_prompt as bus_character_system_prompt


@pytest.fixture
def store(tmp_path, monkeypatch) -> CharacterStore:
    """把进程级角色仓库指向临时目录。"""
    store = CharacterStore(tmp_path / "characters")
    monkeypatch.setattr(carrier, "_store", store)
    return store


def test_two_characters_do_not_mix(store: CharacterStore) -> None:
    first = store.create(name="Aris", cid="aaa", prompt_text="甲的人设")
    second = store.create(name="Bella", cid="bbb", prompt_text="乙的人设")
    assert first.system_prompt() == "甲的人设"
    assert second.system_prompt() == "乙的人设"
    assert [info.name for info in store.list()] == ["Aris", "Bella"]
    assert store.cids() == ["aaa", "bbb"]
    # 只有两类文件
    files = sorted(p.name for p in (store.root / "aaa").iterdir())
    assert files == ["character.toml", "prompt.md"]


def test_default_prompt_is_empty(store: CharacterStore) -> None:
    """默认不带角色设定：新角色 prompt.md 为空。"""
    created = store.create(cid="aaa")
    assert created.prompt == ""
    assert created.system_prompt() == ""


def test_cid_validation_and_case_insensitive_duplicate(store: CharacterStore) -> None:
    for bad in ("../x", "a/b", "..", ".", "-lead", "x" * 33):
        with pytest.raises(ValueError):
            store.create(cid=bad)
    store.create(cid="Aris")
    with pytest.raises(FileExistsError):
        store.create(cid="aris")  # macOS / Windows 会撞成同一目录
    assert store.find("ARIS") == "Aris"


def test_auto_cid_is_12_hex(store: CharacterStore) -> None:
    cid = store.create().cid
    assert len(cid) == 12 and all(ch in "0123456789abcdef" for ch in cid)


def test_seed_default_once_and_no_revival(store: CharacterStore) -> None:
    cid = store.seed_default()
    assert cid is not None
    assert store.seed_default() == cid
    store.soft_delete(cid)
    assert store.cids() == []
    assert store.seed_default() is None  # 删光后不复活
    with pytest.raises(FileNotFoundError):
        store.resolve()


def test_rename_and_prompt_edit(store: CharacterStore) -> None:
    store.create(cid="aaa", name="旧名", prompt_text="旧人设")
    store.rename("aaa", "新名")
    store.set_prompt("aaa", "新人设")
    profile = store.load("aaa")
    assert profile.name == "新名"
    assert profile.system_prompt() == "新人设"


def test_soft_delete_restore_purge(store: CharacterStore) -> None:
    store.create(cid="aaa")
    target = store.soft_delete("aaa")
    assert target.parent.name == ".trash"
    assert store.cids() == []
    trashed = store.trash()
    assert len(trashed) == 1 and trashed[0]["cid"] == "aaa"
    assert store.restore(trashed[0]["name"]) == "aaa"
    assert store.cids() == ["aaa"]
    store.soft_delete("aaa")
    store.purge(store.trash()[0]["name"])
    assert store.trash() == []


def test_old_format_rejected(store: CharacterStore) -> None:
    directory = store.root / "old"
    directory.mkdir(parents=True)
    (directory / "character.toml").write_text('name = "旧角色"\nintro = "旧人设"\n', "utf-8")
    with pytest.raises(ValueError, match="旧格式"):
        store.load("old")


def test_platform_ids_are_derived(store: CharacterStore, monkeypatch) -> None:
    """A 方案：账号只有一个 cid，角色侧不存镜像。"""
    from aris.character import bindings
    from aris.core.bus.platforms import accounts as accounts_contract

    with accounts_contract.override(
        lambda: [
            {"id": "matrix-a", "cid": "aaa"},
            {"id": "matrix-b", "cid": "bbb"},
            {"id": "matrix-c", "cid": "aaa"},
        ]
    ):
        assert bindings.platform_ids_for("aaa") == ["matrix-a", "matrix-c"]
        assert bindings.platform_ids_for("bbb") == ["matrix-b"]


def test_bus_services_and_required_cid(store: CharacterStore) -> None:
    with pytest.raises(TypeError):
        bus_character_system_prompt()  # cid 必填：不给就报错，不静默取默认
    created = bus_character_create("Aris", "aaa", "人设正文")
    assert created["cid"] == "aaa"
    assert bus_character_list()[0]["cid"] == "aaa"
    assert bus_character_system_prompt("aaa") == "人设正文"
    with pytest.raises(FileNotFoundError):
        bus_character_system_prompt("nope")
    deleted = bus_character_delete("aaa")
    assert bus_character_list() == []
    bus_character_restore(deleted["trash"])
    assert bus_character_list()[0]["cid"] == "aaa"


class _StubEngine:
    """够用的假引擎：ChatSession 构造只用到提供方信息。"""

    def __init__(self) -> None:
        self.providers = SimpleNamespace(
            all_model_ids=lambda: ["m1", "m2"],
            chat_models=lambda: ["m1", "m2"],
            all_model_refs=lambda: ["m1", "m2"],
            default_model="m1",
            resolve_default_model=lambda: "m1",
        )


def test_session_takes_character_prompt(store: CharacterStore, tmp_path) -> None:
    store.create(name="Aris", cid="aaa", prompt_text="角色人设")
    session = ChatSession(
        _StubEngine(), model_id="m1", cid="aaa", tools_enabled=False, data_dir=tmp_path
    )
    assert session.cid == "aaa"
    assert session.history[0].content.startswith("角色人设")
    assert "不是对方说的话" in session.history[0].content


def test_session_system_prompt_overrides_character(store: CharacterStore, tmp_path) -> None:
    store.create(name="Aris", cid="aaa", prompt_text="角色人设")
    session = ChatSession(
        _StubEngine(),
        model_id="m1",
        cid="aaa",
        system_prompt="临时人设",
        tools_enabled=False,
        data_dir=tmp_path,
    )
    assert session.history[0].content.startswith("临时人设")


def test_session_uses_and_persists_character_model(store: CharacterStore, tmp_path) -> None:
    store.create(cid="aaa", model="m2")
    session = ChatSession(_StubEngine(), cid="aaa", tools_enabled=False, data_dir=tmp_path)
    assert session.model_id == "m2"  # 角色绑定优先于全局默认
    session.set_model("m1")
    assert store.load("aaa").model == "m1"  # /#model 立即生效并持久
