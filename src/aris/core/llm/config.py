"""LLM 提供方配置：单层 provider（连接）模型与新版 providers.toml 加载。

provider = 连接：协议（api_format）在 provider 层、引用统一 `provider/model`、
id 创建后不可改；fallback 只有顶层一条链；本地与决策投影为同一套抽象
——**决策模型不是 LLM，是单独一类 decision provider**（§4.2 / S7 §3）。

引用解析只按**第一个** `/` 切分：provider id 不允许含 `/`，model id 允许；
解析失败三类（无 `/` / provider 不存在 / model 不在允许列表）都带完整引用与候选。

旧格式键（default_provider_order / transport / formats / 模型级 fallback_models /
retry_count / backoff_base / race_fallback）一律拒绝并给出新格式示例——不提供自动迁移。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .message import ApiFormat

# 对话 / 决策协议族（openai_live 是全双工，v1.x；local 由投影的 model_kind 决定）
CHAT_FORMATS: frozenset[ApiFormat] = frozenset(
    {ApiFormat.CHAT, ApiFormat.RESPONSES, ApiFormat.ANTHROPIC}
)
DECISION_FORMATS: frozenset[ApiFormat] = frozenset(
    {ApiFormat.SYSTEMONE, ApiFormat.OPENAI_DECISIONS}
)

# 旧格式键（出现即拒绝，无自动迁移）
OLD_TOPLEVEL_KEYS: frozenset[str] = frozenset({"default_provider_order"})
OLD_PROVIDER_KEYS: frozenset[str] = frozenset(
    {"transport", "connect_timeout", "retry_count", "backoff_base", "race_fallback"}
)
OLD_MODEL_KEYS: frozenset[str] = frozenset({"formats", "fallback_models"})

DEFAULT_TIMEOUT = 30.0  # 单次尝试超时（秒）；运行期取 min(provider.timeout, 剩余总预算)
DEFAULT_CONNECT_TIMEOUT = 10.0  # 建连超时（秒）


class ProviderConfigError(FileNotFoundError):
    """providers.toml 缺失、旧格式或校验失败。"""


NEW_FORMAT_EXAMPLE = """\
[providers]\
default_model = "deepseek/deepseek-flash"          # 必配；必须是对话模型\
provider_order = ["deepseek"]                      # 只影响展示顺序与 fetch 默认对象\
fallback_models = []                               # 顶层单链 fallback\
\
[[providers.provider]]\
id = "deepseek"                                   # 创建后不可改；不能含 "/"\
name = "DeepSeek"\
api_format = "openai_chat"                        # 协议族（详见 S7 §3.2 表）\
base_url = "https://api.deepseek.com"             # API 前缀（含版本段），适配器只拼协议后缀\
api_key_env = "DEEPSEEK_API_KEY"\
timeout = 30\
\
  [[providers.provider.models]]\
  id = "deepseek-flash"\
  name = "DeepSeek Flash"\
  request_name = "deepseek-flash"\
  context_length = 1000000\
  capabilities = ["tools", "reasoning"]\
  # 思考档位（§4.3.1，原样透传、不做映射）；缺省时不传、跟提供方默认\
  # thinking_default = "high"\
  # thinking = { efforts = ["low", "high", "max"], off_supported = true }\
"""


@dataclass
class LLMModel:
    """provider 内的一个模型（id provider 内唯一、创建后不可改、可含 `/`）。"""

    id: str
    name: str
    request_name: str
    context_length: int | None = None
    capabilities: list[str] = field(
        default_factory=list
    )  # tools / reasoning / vision / audio_in / audio_out
    thinking_default: str | None = None  # 档位字符串；None = 不传、跟提供方默认（§4.3.1）
    thinking_efforts: list[str] = field(default_factory=list)  # 该模型支持的档位原样列表
    thinking_off_supported: bool = False  # 是否支持显式关闭（如 OpenAI none / DeepSeek disabled）
    model_kind: str | None = None  # 本地投影专用：chat / decision（None = 由 api_format 决定）


@dataclass
class LLMProvider:
    """一个 provider（连接）：一种协议、一组模型；id 创建后不可改。"""

    id: str
    name: str
    api_format: ApiFormat
    base_url: str = ""  # local 投影无 base_url
    api_key_env: str = ""
    timeout: float = DEFAULT_TIMEOUT
    models: list[LLMModel] = field(default_factory=list)
    origin: str = "config"  # config = providers.toml；local = inference 投影（不序列化）

    def get_model(self, model_id: str) -> LLMModel | None:
        """按模型 id（provider 内唯一）查找，找不到返回 None。"""
        for m in self.models:
            if m.id == model_id:
                return m
        return None


@dataclass
class ProviderConfig:
    """顶层配置：默认模型 + 展示顺序 + 顶层单链 fallback + provider 集合。"""

    default_model: str
    provider_order: list[str] = field(default_factory=list)
    fallback_models: list[str] = field(default_factory=list)
    providers: list[LLMProvider] = field(default_factory=list)

    def __post_init__(self) -> None:
        """顶层一致性校验：fallback 链内不允许重复引用。"""
        seen: set[str] = set()
        for ref in self.fallback_models:
            if ref in seen:
                raise ProviderConfigError(f"fallback_models 重复引用 {ref!r}；链内每一项必须唯一")
            seen.add(ref)

    # ---- 引用解析（§4：只按第一个 / 切分，三类失败都带完整引用与候选） ----

    def resolve(self, ref: str) -> tuple[LLMProvider, LLMModel]:
        """解析 `provider/model` 引用；失败抛 ProviderConfigError（带引用与候选）。"""
        if "/" not in ref:
            raise ProviderConfigError(
                f"模型引用 {ref!r} 缺少 provider 前缀（应为 provider/model）；"
                + "可用："
                + ", ".join(self.all_model_refs())
                or "（无）"
            )
        pid, mid = ref.split("/", 1)
        provider = next((p for p in self.providers if p.id == pid), None)
        if provider is None:
            known = ", ".join(p.id for p in self.providers) or "（无）"
            raise ProviderConfigError(
                f"模型引用 {ref!r} 的 provider {pid!r} 不存在；可用 provider：{known}"
            )
        model = provider.get_model(mid)
        if model is None:
            candidates = ", ".join(m.id for m in provider.models) or "（无）"
            raise ProviderConfigError(
                f"模型引用 {ref!r}：provider {pid!r} 下不存在模型 {mid!r}；"
                + f"该 provider 可用模型：{candidates}"
            )
        return provider, model

    # ---- 模型分类（对话 / 决策；全双工 v1.x 无消费方） ----

    def _kind_ok(self, provider: LLMProvider, model: LLMModel, kind: str) -> bool:
        if provider.origin == "local":
            return model.model_kind == kind
        if kind == "chat":
            return provider.api_format in CHAT_FORMATS
        return provider.api_format in DECISION_FORMATS

    def is_chat_ref(self, ref: str) -> bool:
        """引用是否指向对话模型。"""
        try:
            provider, model = self.resolve(ref)
        except ProviderConfigError:
            return False
        return self._kind_ok(provider, model, "chat")

    def is_decision_ref(self, ref: str) -> bool:
        """引用是否指向决策模型。"""
        try:
            provider, model = self.resolve(ref)
        except ProviderConfigError:
            return False
        return self._kind_ok(provider, model, "decision")

    # ---- 列表视图 ----

    def ordered_providers(self) -> list[LLMProvider]:
        """provider_order 在前（只影响展示与 fetch 取序），其余按文件出现顺序补齐。"""
        by_id = {p.id: p for p in self.providers}
        ordered: list[LLMProvider] = []
        seen: set[str] = set()
        for pid in self.provider_order:
            p = by_id.get(pid)
            if p is not None and pid not in seen:
                ordered.append(p)
                seen.add(pid)
        for p in self.providers:
            if p.id not in seen:
                ordered.append(p)
                seen.add(p.id)
        return ordered

    def all_model_refs(self) -> list[str]:
        """全部模型引用（provider/model，按展示顺序）。"""
        refs: list[str] = []
        for p in self.ordered_providers():
            for m in p.models:
                ref = p.id + "/" + m.id
                if ref not in refs:
                    refs.append(ref)
        return refs

    def chat_models(self) -> list[str]:
        """全部对话模型引用（provider/model）。"""
        return [ref for ref in self.all_model_refs() if self.is_chat_ref(ref)]

    def decision_models(self) -> list[str]:
        """全部决策模型引用（本地 decision / systemone / openai_decisions）。"""
        return [ref for ref in self.all_model_refs() if self.is_decision_ref(ref)]


# ---- 加载与校验（§4：旧键拒绝，无自动迁移） ----


def _reject_old_keys(data: dict, path: Path) -> None:
    """发现旧格式键直接抛 ProviderConfigError，附新格式示例。"""
    message = str(path) + " 使用了已删除的旧格式键（不提供自动迁移）："
    problems: list[str] = [str(key) for key in OLD_TOPLEVEL_KEYS if key in data]
    for entry in data.get("providers", {}).get("provider", []):
        pid = str(entry.get("id", "?"))
        problems.extend(str(pid) + "." + str(key) for key in OLD_PROVIDER_KEYS if key in entry)
        for model in entry.get("models", []):
            mid = str(model.get("id", "?"))
            problems.extend(
                str(pid) + "/" + mid + "." + str(key) for key in OLD_MODEL_KEYS if key in model
            )
        if problems:
            raise ProviderConfigError(
                message + ", ".join(problems) + "\n\n新格式示例：\n" + NEW_FORMAT_EXAMPLE
            )


def _parse_models(entry: dict, pid: str, path: Path) -> list[LLMModel]:
    """解析 provider 内模型列表（id 唯一非空；含 / 允许）。"""
    models: list[LLMModel] = []
    seen: set[str] = set()
    for model in entry.get("models", []):
        mid = model.get("id")
        if not mid or not isinstance(mid, str):
            raise ProviderConfigError(str(path) + "：provider " + pid + " 存在缺少 id 的模型条目")
        if mid in seen:
            raise ProviderConfigError(
                str(path) + "：provider " + pid + " 内模型 id 重复：" + mid,
            )
        seen.add(mid)
        models.append(
            LLMModel(
                id=mid,
                name=str(model.get("name", mid)),
                request_name=str(model.get("request_name", mid)),
                context_length=model.get("context_length"),
                capabilities=[str(c) for c in model.get("capabilities", [])],
                **_parse_thinking(model, pid, mid, path),
            )
        )
    return models


def _parse_thinking(model: dict, pid: str, mid: str, path: Path) -> dict:
    """解析模型思考档位元信息（§4.3.1：原样档位表 + 是否支持显式关闭）。

    `thinking_default` 是档位字符串（None = 不传、跟提供方默认）；旧的布尔口径已废弃，
    这里直接拒绝并提示迁移，避免静默把 false 当成档位。
    """
    default = model.get("thinking_default")
    if default is not None and not isinstance(default, str):
        raise ProviderConfigError(
            str(path)
            + "：provider "
            + pid
            + " 的模型 "
            + mid
            + ' 的 thinking_default 必须是档位字符串（如 "low"），布尔口径已废弃（§4.3.1）'
        )
    thinking = model.get("thinking", {})
    if not isinstance(thinking, dict):
        raise ProviderConfigError(
            str(path) + "：provider " + pid + " 的模型 " + mid + " 的 thinking 必须是表"
        )
    efforts_raw = thinking.get("efforts", [])
    if not isinstance(efforts_raw, list):
        raise ProviderConfigError(
            str(path) + "：provider " + pid + " 的模型 " + mid + " 的 thinking.efforts 必须是数组"
        )
    off_supported = thinking.get("off_supported", False)
    if not isinstance(off_supported, bool):
        raise ProviderConfigError(
            str(path)
            + "：provider "
            + pid
            + " 的模型 "
            + mid
            + " 的 thinking.off_supported 必须是布尔值"
        )
    return {
        "thinking_default": default,
        "thinking_efforts": [str(level) for level in efforts_raw],
        "thinking_off_supported": off_supported,
    }


def load_providers(path: str | Path) -> ProviderConfig:
    """加载新版 providers.toml（单层 provider；旧键直接拒绝）。"""
    p = Path(path)
    if not p.exists():
        raise ProviderConfigError(
            f"提供方配置文件不存在: {p}"
            "（首次启动会把模板播种到 data/config/providers.toml，按需补 api_key_env）"
        )
    with p.open("rb") as f:
        data = tomllib.load(f)
    _reject_old_keys(data, p)

    providers: list[LLMProvider] = []
    seen_provider_ids: set[str] = set()
    for entry in data.get("providers", {}).get("provider", []):
        pid = entry.get("id")
        if not pid or not isinstance(pid, str):
            raise ProviderConfigError(str(p) + "：provider 条目缺少非空 id")
        if "/" in pid:
            raise ProviderConfigError(
                str(p) + "：provider id 不能包含 /（" + pid + "）——model id 才允许"
            )
        if pid in seen_provider_ids:
            raise ProviderConfigError(str(p) + "：provider id 重复：" + pid)
        seen_provider_ids.add(pid)
        format_raw = entry.get("api_format", "openai_chat")
        try:
            api_format = ApiFormat(format_raw)
        except ValueError as e:
            raise ProviderConfigError(
                str(p) + "：provider " + pid + " 的 api_format 未知：" + str(format_raw)
            ) from e
        if api_format is ApiFormat.OPENAI_LIVE:
            raise ProviderConfigError(
                str(p) + "：api_format=openai_live 属于全双工，为 v1.x 支持；v1.0 请改用其他协议"
            )
        if api_format is ApiFormat.LOCAL:
            raise ProviderConfigError(
                str(p) + "：api_format=local 为本地推理投影，不写进 providers.toml"
            )
        providers.append(
            LLMProvider(
                id=pid,
                name=str(entry.get("name", pid)),
                api_format=api_format,
                base_url=str(entry.get("base_url", "")),
                api_key_env=str(entry.get("api_key_env", "")),
                timeout=float(entry.get("timeout", DEFAULT_TIMEOUT)),
                models=_parse_models(entry, pid, p),
            )
        )

    config = ProviderConfig(
        default_model=str(data.get("default_model", "")),
        provider_order=[str(x) for x in data.get("provider_order", [])],
        fallback_models=[str(x) for x in data.get("fallback_models", [])],
        providers=providers,
    )
    _validate(config, p)
    return config


def _validate(config: ProviderConfig, path: Path) -> None:
    """加载期校验（§4）：缺默认 / 无效引用 / 重复 fallback / order 未列项自动追加不报错。"""
    if not config.default_model:
        raise ProviderConfigError(
            str(path)
            + "：default_model 必配（应为 provider/model 形式的对话模型）\n\n新格式示例：\n"
            + NEW_FORMAT_EXAMPLE
        )
    try:
        config.resolve(config.default_model)
    except ProviderConfigError as e:
        raise ProviderConfigError(str(path) + "：default_model 无效——" + str(e)) from e
    if not config.is_chat_ref(config.default_model):
        raise ProviderConfigError(
            str(path) + "：default_model 必须指向对话模型（" + config.default_model + "）"
        )
    seen_fallback: set[str] = set()
    for ref in config.fallback_models:
        if ref in seen_fallback:
            raise ProviderConfigError(str(path) + "：fallback_models 存在重复项：" + ref)
        seen_fallback.add(ref)
        try:
            config.resolve(ref)
        except ProviderConfigError as e:
            raise ProviderConfigError(str(path) + "：fallback_models 引用无效——" + str(e)) from e
        if not config.is_chat_ref(ref):
            raise ProviderConfigError(
                str(path) + "：fallback_models 只能包含对话模型（" + ref + "）"
            )
    seen_order: set[str] = set()
    for pid in config.provider_order:
        if pid in seen_order:
            raise ProviderConfigError(str(path) + "：provider_order 存在重复项：" + pid)
        seen_order.add(pid)
        if not any(p.id == pid for p in config.providers):
            raise ProviderConfigError(
                str(path) + "：provider_order 引用了不存在的 provider：" + pid
            )


def make_local_provider(models: list[LLMModel]) -> LLMProvider:
    """本地推理投影：固定 id=local 的 provider（origin=local，不写进配置文件）。"""
    return LLMProvider(
        id="local",
        name="本地模型",
        api_format=ApiFormat.LOCAL,
        models=models,
        origin="local",
    )
