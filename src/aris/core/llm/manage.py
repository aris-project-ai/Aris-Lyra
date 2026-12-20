"""提供商管理服务——增删提供方/模型（注册 `llm.providers.*` 总线服务）。

供 WebUI（`aris web`）等常驻服务经 `core.call` 调用，模块间不走直连 import。
写回统一走 `fetch.write_providers`（先备份 .bak + tomli_w 结构化序列化）。
权限边界：本模块只做数据操作，路由层的输入校验（表单→URL 参数）由调用方负责，
这里仍做基本合法性校验（id 白名单 / base_url scheme），防越权误用。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlparse

from aris.core.bus import provide
from aris.infra.settings import get_settings

from .config import LLMModel, LLMProvider, ProviderConfig, load_providers
from .fetch import write_providers
from .message import ApiFormat

# 合法 id：小写字母、数字、连字符（fullmatch 防尾部换行绕过）
_ID_RE = re.compile(r"[a-z0-9-]+")


def _providers_path() -> Path:
    """返回 providers.toml 路径（独立函数便于测试替换）。"""
    return get_settings().llm_providers_file


def _load() -> ProviderConfig:
    """从 providers.toml 加载配置。"""
    return load_providers(_providers_path())


def _save(cfg: ProviderConfig) -> None:
    """写回 providers.toml（write_providers 负责备份 + 序列化）。"""
    write_providers(_providers_path(), cfg)


def _valid_id(value: str) -> bool:
    """校验 id 合法性：小写字母/数字/连字符全匹配。"""
    return bool(_ID_RE.fullmatch(value))


def providers_load() -> ProviderConfig:
    """加载全部提供方配置（含 models 明细）。"""
    return _load()


def provider_add(pid: str, name: str, base_url: str, api_key_env: str) -> bool:
    """添加新提供方；id 已存在或参数非法时返回 False 不写盘。"""
    if not _valid_id(pid):
        return False
    scheme = urlparse(base_url).scheme
    if scheme not in ("http", "https"):
        return False
    cfg = _load()
    if any(p.id == pid for p in cfg.providers):
        return False
    cfg.providers.append(
        LLMProvider(
            id=pid,
            name=name,
            api_format=ApiFormat.CHAT,  # provider_add 默认创建对话连接
            base_url=base_url,
            api_key_env=api_key_env,
        )
    )
    _save(cfg)
    return True


def reference_scan(pid: str, model_id: str | None = None) -> list[str]:
    """§6 引用扫描：返回引用了该 provider（或具体模型）的位置清单。

    本函数只扫 core 可读源（providers.toml 的 default_model / fallback_models 与
    decision.toml 的 model）；会话存储与角色绑定属于 chat / character 模块，
    由删除入口经总线探询（S9/S11 接线）。
    """
    cfg = _load()
    hits: list[str] = []
    for ref in [cfg.default_model, *cfg.fallback_models]:
        ref_pid, _, ref_mid = ref.partition("/")
        if ref_pid != pid:
            continue
        if model_id is None or ref_mid == model_id:
            hits.append(f"providers.toml: {ref}")
    # 决策模型（decision.toml，随档；core 经 infra.toml 读）
    import tomllib

    from aris.infra.toml import config_path

    dpath = config_path("decision.toml")
    if dpath is not None and dpath.exists():
        try:
            with dpath.open("rb") as f:
                dcfg = tomllib.load(f)
            dref = str(dcfg.get("model", ""))
            d_pid, _, d_mid = dref.partition("/")
            if d_pid == pid and (model_id is None or d_mid == model_id):
                hits.append(f"decision.toml: {dref}")
        except OSError, tomllib.TOMLDecodeError:
            hits.append("decision.toml: <unreadable>")  # fail closed
    return hits


def provider_delete(pid: str) -> list[str]:
    """删除提供方；被引用时拒绝并返回引用清单（§6），成功返回 []。"""
    hits = reference_scan(pid)
    if hits:
        return hits
    cfg = _load()
    cfg.providers = [p for p in cfg.providers if p.id != pid]
    cfg.provider_order = [o for o in cfg.provider_order if o != pid]
    _save(cfg)
    return []


def model_add(pid: str, model_id: str, model_name: str, context_length: int) -> bool:
    """给指定提供方添加模型；model id 全局重复或参数非法返回 False。"""
    if not _valid_id(pid) or not _valid_id(model_id):
        return False
    cfg = _load()
    provider = next((p for p in cfg.providers if p.id == pid), None)
    if provider is None:
        return False
    if any(m.id == model_id for p in cfg.providers for m in p.models):
        return False
    provider.models.append(
        LLMModel(
            id=model_id,
            name=model_name or model_id,
            request_name=model_id,
            context_length=context_length or None,
        )
    )
    _save(cfg)
    return True


def model_delete(pid: str, model_id: str) -> None:
    """从指定提供方删除模型（只动该提供方自己的 models 表）。"""
    cfg = _load()
    provider = next((p for p in cfg.providers if p.id == pid), None)
    if provider is None:
        return
    provider.models = [m for m in provider.models if m.id != model_id]
    _save(cfg)


def providers_check() -> list[tuple[str, str]]:
    """配置体检：返回 ``[(level, message)]``，level ∈ error / warning。

    `aris llm check`、`aris doctor` 与 `aris serve` 的 core.llm 探针共用这一份判断，
    避免同一件事在两处得出不同结论（原实现散在 CLI 里）。
    """
    cfg = _load()
    issues: list[tuple[str, str]] = []
    known = {p.id for p in cfg.providers}
    issues += [
        ("error", f"default_provider_order 引用不存在的提供方: {pid}")
        for pid in cfg.provider_order
        if pid not in known
    ]
    issues += [("error", f"提供方 {p.id} 模型列表为空") for p in cfg.providers if not p.models]
    issues += [
        ("error", f"提供方 {p.id} 缺 API key：请在 data/config/secrets.toml 设置 {p.api_key_env}")
        for p in cfg.providers
        # 空 api_key_env = 无鉴权端点(本地 Ollama 等),不是缺 key
        if p.api_key_env and not os.environ.get(p.api_key_env)
    ]
    if not cfg.default_model:
        issues.append(("warning", "default_model 未配置，CLI 将自动兜底取第一个可用模型"))
    elif cfg.default_model not in cfg.all_model_refs():
        issues.append(
            ("warning", f"default_model {cfg.default_model} 不存在于任何提供方，将自动兜底")
        )
    return issues


# ---- 总线服务注册 ----
provide("llm.providers.load", providers_load)
provide("llm.providers.add", provider_add)
provide("llm.providers.delete", provider_delete)
provide("llm.providers.model_add", model_add)
provide("llm.providers.model_delete", model_delete)
provide("llm.providers.check", providers_check)
