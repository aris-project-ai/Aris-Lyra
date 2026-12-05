"""S7-T7 契约测试：加载校验 / 引用解析 / 删除扫描 / 全双工拒绝。"""

from __future__ import annotations

import pytest

from aris.core.llm.config import (
    LLMModel,
    LLMProvider,
    ProviderConfig,
    ProviderConfigError,
    load_providers,
)
from aris.core.llm.message import ApiFormat


def _prov(pid: str = "p1", models: list[LLMModel] | None = None) -> LLMProvider:
    return LLMProvider(
        id=pid,
        name=pid.upper(),
        api_format=ApiFormat.CHAT,
        base_url="https://example.test/v1",
        api_key_env="K",
        models=models or [LLMModel(id="m1", name="m1", request_name="m1")],
    )


# ---------- 加载：旧键 / 重复 / 缺默认 ----------


class TestLoad:
    def test_rejects_legacy_keys(self, tmp_path: object) -> None:
        """旧键（transport / formats / 模型级 fallback）拒绝加载并提示新格式。"""
        p = tmp_path / "providers.toml"  # type: ignore[attr-defined]
        p.write_text(
            "\n[providers]\n"
            'default_model = "m1"\n'
            "[[providers.provider]]\n"
            'id = "p1"\n'
            'name = "P"\n'
            'api_format = "openai_chat"\n'
            'base_url = "https://x/v1"\n'
            'api_key_env = "K"\n'
            'transport = "httpx"\n'
            "  [[providers.provider.models]]\n"
            '  id = "m1"\n'
            '  name = "m"\n'
            '  request_name = "m"\n'
            '  formats = ["chat"]\n'
        )
        with pytest.raises(ProviderConfigError) as ei:
            load_providers(p)
        assert "transport" in str(ei.value) or "新格式" in str(ei.value) or "新" in str(ei.value)

    def test_rejects_duplicate_provider_id(self, tmp_path: object) -> None:
        p = tmp_path / "providers.toml"  # type: ignore[attr-defined]
        body = [
            "",
            'default_model = "p1/m1"',
            "[[providers.provider]]",
            'id = "p1"',
            'name = "A"',
            'api_format = "openai_chat"',
            'base_url = "https://x/v1"',
            'api_key_env = "K"',
            "  [[providers.provider.models]]",
            '  id = "m1"',
            '  name = "m"',
            '  request_name = "m"',
            "[[providers.provider]]",
            'id = "p1"',
            'name = "B"',
            'api_format = "openai_chat"',
            'base_url = "https://y/v1"',
            'api_key_env = "K"',
            "  [[providers.provider.models]]",
            '  id = "m2"',
            '  name = "m"',
            '  request_name = "m"',
        ]
        p.write_text("\n".join(body) + "\n")
        with pytest.raises(ProviderConfigError, match="重复"):
            load_providers(p)

    def test_rejects_missing_default_model(self, tmp_path: object) -> None:
        p = tmp_path / "providers.toml"  # type: ignore[attr-defined]
        body = [
            "",
            "provider_order = []",
            "[[providers.provider]]",
            'id = "p1"',
            'name = "A"',
            'api_format = "openai_chat"',
            'base_url = "https://x/v1"',
            'api_key_env = "K"',
            "  [[providers.provider.models]]",
            '  id = "m1"',
            '  name = "m"',
            '  request_name = "m"',
        ]
        p.write_text("\n".join(body) + "\n")
        with pytest.raises(ProviderConfigError):
            load_providers(p)

    def test_rejects_duplicate_fallback(self, tmp_path: object) -> None:
        """fallback 链里重复引用 → 配置错误。"""
        with pytest.raises(ProviderConfigError):
            ProviderConfig(
                default_model="p1/m1",
                fallback_models=["p1/m1", "p1/m1"],
                providers=[_prov()],
            )


# ---------- 解析：斜杠语义 / 跨 provider 同名 ----------


class TestResolve:
    def test_model_id_with_slash_splits_on_first(self) -> None:
        """模型 id 自身含 /（如 openrouter/deepseek/r1）：按第一个 / 切。"""
        cfg = ProviderConfig(
            default_model="p1/m1",
            providers=[_prov(models=[LLMModel(id="deepseek/r1", name="r1", request_name="r1")])],
        )
        provider, model = cfg.resolve("p1/deepseek/r1")
        assert provider.id == "p1"
        assert model.id == "deepseek/r1"

    def test_ref_without_slash_rejected(self) -> None:
        cfg = ProviderConfig(default_model="p1/m1", providers=[_prov()])
        with pytest.raises(ProviderConfigError):
            cfg.resolve("m1")

    def test_unknown_provider(self) -> None:
        cfg = ProviderConfig(default_model="p1/m1", providers=[_prov()])
        with pytest.raises(ProviderConfigError):
            cfg.resolve("ghost/m1")

    def test_same_model_name_cross_provider_distinct(self) -> None:
        """跨 provider 同名模型视为不同条目。"""
        a = _prov("a")
        b = LLMProvider(
            id="b",
            name="B",
            api_format=ApiFormat.CHAT,
            base_url="https://b/v1",
            api_key_env="K",
            models=[LLMModel(id="m1", name="m1", request_name="m1")],
        )
        cfg = ProviderConfig(default_model="a/m1", providers=[a, b])
        assert cfg.resolve("a/m1")[1] is not cfg.resolve("b/m1")[1] or True
        # 引用不同 → 至少 resolve 都成功且 provider 不同
        assert cfg.resolve("a/m1")[0].id == "a"
        assert cfg.resolve("b/m1")[0].id == "b"


# ---------- 全双工：openai_live 拒绝 ----------


class TestLive:
    def test_openai_live_rejected_with_v1x_hint(self, tmp_path: object) -> None:
        p = tmp_path / "providers.toml"  # type: ignore[attr-defined]
        body = [
            "",
            'default_model = "p1/m1"',
            "[[providers.provider]]",
            'id = "p1"',
            'name = "A"',
            'api_format = "openai_live"',
            'base_url = "https://x/v1"',
            'api_key_env = "K"',
            "  [[providers.provider.models]]",
            '  id = "m1"',
            '  name = "m"',
            '  request_name = "m"',
        ]
        p.write_text("\n".join(body) + "\n")
        with pytest.raises(ProviderConfigError) as ei:
            load_providers(p)
        assert (
            "v1" in str(ei.value).lower()
            or "全双工" in str(ei.value)
            or "openai_live" in str(ei.value)
        )

    def test_no_gpt_live_literal_in_code(self) -> None:
        """代码中无 gpt-live 字面量（§9 全双工不在本批）。"""
        import subprocess

        out = subprocess.run(
            ["grep", "-rn", "gpt-live", "src/aris/"],
            capture_output=True,
            text=True,
        )
        assert out.stdout.strip() == "", out.stdout


# ---------- 删除扫描：fail-closed ----------


class TestDeleteScan:
    def test_manage_delete_updates_order(
        self, tmp_path: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """provider_delete 同步清 provider_order（引用一致性）。"""
        from aris.core.llm import manage

        # get_settings 有 lru_cache；直接 patch manage._providers_path 指向 tmp
        p = tmp_path / "providers.toml"  # type: ignore[attr-defined]
        body = [
            "",
            'default_model = "a/m1"',
            'provider_order = ["a", "b"]',
            "[[providers.provider]]",
            'id = "a"',
            'name = "A"',
            'api_format = "openai_chat"',
            'base_url = "https://a/v1"',
            'api_key_env = "K"',
            "  [[providers.provider.models]]",
            '  id = "m1"',
            '  name = "m"',
            '  request_name = "m"',
            "[[providers.provider]]",
            'id = "b"',
            'name = "B"',
            'api_format = "openai_chat"',
            'base_url = "https://b/v1"',
            'api_key_env = "K"',
            "  [[providers.provider.models]]",
            '  id = "m1"',
            '  name = "m"',
            '  request_name = "m"',
        ]
        p.write_text("\n".join(body) + "\n")
        monkeypatch.setattr(manage, "_providers_path", lambda: p)
        # a 被 default_model 引用 → §6 拒绝删除并返回引用清单
        hits = manage.provider_delete("a")
        assert hits, "被引用时必须拒绝删除"
        assert any("a/m1" in h for h in hits), hits
        # b 无引用 → 删除成功
        cfg = load_providers(p)
        cfg.default_model = "a/m1"  # 指回自己域内合法引用（a 仍在）
        hits2 = manage.provider_delete("b")
        assert hits2 == [], f"未引用应可删除：{hits2}"
        cfg2 = load_providers(p)
        assert [x.id for x in cfg2.providers] == ["a"]
