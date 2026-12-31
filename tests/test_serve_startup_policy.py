"""S10.6 T1/T2：三档启动配置与本地消费者判据、待用态。"""

from __future__ import annotations

import pytest

from aris.serve.conf import ServeConfig, StartupMode, get_serve_config
from aris.serve.policy import decide_startup


@pytest.fixture
def _isolated_data(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """隔离到空 <data>/，避免读到本机真实角色与知识库。"""
    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))
    config = tmp_path / "config"
    config.mkdir()
    (config / "platforms.toml").write_text("allow_mention = true\n", encoding="utf-8")


def test_startup_mode_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """非法 startup_mode 直接报错，不静默兜底。"""
    monkeypatch.setattr("aris.serve.conf.load_config", lambda *a: ServeConfig(startup_mode="bogus"))
    get_serve_config.cache_clear()
    with pytest.raises(ValueError, match="startup_mode"):
        get_serve_config()
    get_serve_config.cache_clear()


def test_always_and_lazy_ignore_consumers(_isolated_data) -> None:
    always = decide_startup(StartupMode.ALWAYS)
    assert (always.pg, always.embed, always.memory) == (True, True, True)
    lazy = decide_startup(StartupMode.LAZY)
    assert (lazy.pg, lazy.embed, lazy.memory) == (False, False, False)


def test_on_demand_no_consumers_even_with_pgdata(_isolated_data, tmp_path) -> None:
    """pgdata/ 存在不算消费者：撤销绑定、关知识库后不拉 PG。"""
    (tmp_path / "pgdata").mkdir()
    (tmp_path / "knowledge").mkdir()
    decision = decide_startup(StartupMode.ON_DEMAND)
    assert (decision.pg, decision.embed, decision.memory) == (False, False, False)


def test_on_demand_platform_account(_isolated_data, tmp_path) -> None:
    """启用平台且有账号 → 拉 PG 拉起去重表；不触发 embedding。"""
    (tmp_path / "config" / "platforms.toml").write_text(
        '[[accounts]]\nid = "main"\ntype = "matrix"\nenabled = true\n',
        encoding="utf-8",
    )
    decision = decide_startup(StartupMode.ON_DEMAND)
    assert decision.pg is True
    assert decision.embed is False
    assert decision.memory is False


def test_on_demand_knowledge_source(_isolated_data, tmp_path) -> None:
    """知识库有源文件 → 拉 PG + embedding。"""
    kb = tmp_path / "knowledge"
    kb.mkdir()
    (kb / "note.md").write_text("hello", encoding="utf-8")
    decision = decide_startup(StartupMode.ON_DEMAND)
    assert (decision.pg, decision.embed, decision.memory) == (True, True, False)


def test_on_demand_lite_vs_full_library(_isolated_data, tmp_path) -> None:
    """lite 绑定只触发记忆步骤；非 lite 文件视为 full 库，触发 PG + embedding。"""
    character = tmp_path / "characters" / "cid1"
    character.mkdir(parents=True)
    (character / "character.toml").write_text('library_id = "lite-1"\n', encoding="utf-8")
    libs = tmp_path / "memory" / "libraries"
    libs.mkdir(parents=True)
    (libs / "lite-1.sqlite").write_bytes(b"")
    decision = decide_startup(StartupMode.ON_DEMAND)
    assert (decision.pg, decision.embed, decision.memory) == (False, False, True)

    (character / "character.toml").write_text('library_id = "full-1"\n', encoding="utf-8")
    decision = decide_startup(StartupMode.ON_DEMAND)
    assert (decision.pg, decision.embed, decision.memory) == (True, True, True)


def test_on_demand_respects_module_switches(_isolated_data, tmp_path) -> None:
    """store / inference 关闭时不因消费者存在而预拉对应步骤。"""
    kb = tmp_path / "knowledge"
    kb.mkdir()
    (kb / "note.md").write_text("hello", encoding="utf-8")
    (tmp_path / "config" / "modules.toml").write_text(
        "[modules]\nstore = false\ninference = false\n",
        encoding="utf-8",
    )
    decision = decide_startup(StartupMode.ON_DEMAND)
    assert (decision.pg, decision.embed) == (False, False)


def test_on_demand_deferred_enables_lazy_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """on_demand 未预拉 PG 时，运行期首次使用也走单飞闸门（S11.1 兜底）。"""
    from aris.infra.modules import ModulesState
    from aris.serve import serve
    from aris.serve.steps import ServeStep
    from aris.store.startup import StartupState, gate

    monkeypatch.setattr(
        "aris.serve.get_serve_config",
        lambda: ServeConfig(startup_mode=StartupMode.ON_DEMAND),
    )
    monkeypatch.setattr("aris.infra.instance_lock.acquire", lambda: object())
    monkeypatch.setattr("aris.serve.assemble", lambda: None)
    monkeypatch.setattr("aris.serve._module_state", lambda: ModulesState({}, {}))
    monkeypatch.setattr("aris.serve.run_plan", lambda *a, **k: ([], []))
    monkeypatch.setattr(
        "aris.serve.build_steps",
        lambda config: [ServeStep("store.db", "store.db", lambda: "", deferred_reason="无消费者")],
    )
    assert serve() == 0
    assert gate.enabled is True
    assert gate.state == StartupState.IDLE
    gate.disable()


def test_explicit_only_overrides_deferred(monkeypatch: pytest.MonkeyPatch) -> None:
    """显式 --only store.db 不受 on_demand 待用影响（--only 语义不变）。"""
    from aris.serve import _honor_explicit_only, run_plan
    from aris.serve.steps import ServeStep

    calls: list[str] = []
    step = ServeStep(
        "store.db",
        "store.db",
        lambda: "probe",
        start=lambda: calls.append("start") or "started",
        deferred_reason="无消费者（待用）",
    )
    run_plan([step])
    assert calls == []
    plan = _honor_explicit_only([step], ["store.db"])
    outcomes, _ = run_plan(plan)
    assert outcomes[0].status == "ok"
    assert calls == ["start"]
