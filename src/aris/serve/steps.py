"""serve 的启动步骤表：每一步的探针（只读）与启动动作。

三类步骤（见 docs/forAiDoc/SERVE.md 第 2 节）：

- ① **import 即就绪**（core / character / behavior）：``start=None``，探针只做自检
- ② **需要外部资源**（data / store.db / store.embed / knowledge）：启动动作由模块自己
  经总线提供（``store.start`` / ``store.embed_preload`` / ``knowledge.start``）；
  ``<data>`` 只做 ``<data>/`` 目录分层（可迁移性 D14），没有对应模块
- ③ **入口**（webui）：``blocks=True``，由编排方在打完启动清单后调用（它会阻塞
  到 Ctrl-C）

步骤顺序 = :func:`build_steps` 返回的列表顺序；新增步骤只改本文件。
探针**只读**（不启动任何东西），失败即抛异常——serve 据此打印 `✗` 并按档位处理。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aris.service.autorun import start as bus_autorun_start
from aris.service.autorun import status as bus_autorun_status
from aris.service.autorun import stop as bus_autorun_stop
from aris.service.behavior.mcp import status as bus_behavior_mcp_status
from aris.service.behavior.skills import list as bus_behavior_skills_list
from aris.service.character import list as bus_character_list
from aris.service.character import resolve as bus_character_resolve
from aris.service.character import system_prompt as bus_character_system_prompt
from aris.service.core.llm.providers import check as bus_core_llm_providers_check
from aris.service.inference import status as bus_inference_status
from aris.service.knowledge import start as bus_knowledge_start
from aris.service.knowledge import status as bus_knowledge_status
from aris.service.memory import start as bus_memory_start
from aris.service.memory import status as bus_memory_status
from aris.service.platforms import start as bus_platforms_start
from aris.service.platforms import status as bus_platforms_status
from aris.service.platforms import stop as bus_platforms_stop
from aris.service.store import db_status as bus_store_db_status
from aris.service.store import start as bus_store_start
from aris.service.store import stop as bus_store_stop
from aris.service.store.embed import dimension as bus_store_embed_dimension
from aris.service.store.embed import preload as bus_store_embed_preload
from aris.service.store.embed import status as bus_store_embed_status
from aris.service.webui import probe as bus_webui_probe
from aris.service.webui import start as bus_webui_start

from ..behavior.runtime import assembly_error, get_runtime, peek_runtime
from ..infra.settings import get_settings
from .conf import ServeConfig


@dataclass(frozen=True)
class ServeStep:
    """一个启动步骤（SERVE.md §3 / §5）。

    level：`fatal`（立即中止）/ `required`（继续启动、结束时退出 1）/ `optional`。
    resident：常驻步骤（WebUI / platforms）；有 resident 才保持前台。
    needs：**只决定启动顺序与 `--only` 闭包**，不再「依赖失败就跳过依赖方」。
    """

    name: str
    label: str
    probe: Callable[[], str]
    level: str = "optional"  # fatal / required / optional
    start: Callable[[], str | None] | None = None  # None = import 即就绪，无启动动作
    stop: Callable[[], object] | None = None  # 收尾动作（幂等；失败只记 warning）
    needs: tuple[str, ...] = ()  # 只排序 / 闭包，不级联跳过
    blocks: bool = False  # True = 阻塞步骤（WebUI），编排方最后调用
    resident: bool = False  # 常驻步骤（有它才保持前台）
    deferred_reason: str = ""  # 非空 = 策略判定「待用」，不执行探针与启动


def _probe_services() -> str:
    """探针：组装后的服务表是否覆盖各模块声明的依赖（缺一即报，不静默）。

    清单由各模块自己声明（模块包里的 ``REQUIRED_SERVICES``），serve 只负责启动时
    统一核验——**不在这里维护一份名单**：名单写在 serve 里就必然和模块漂移。
    按 ``assemble()`` 注入的实际装配集核验；未注入装配集时保守核验全部模块。
    """
    import importlib

    from ..core.bus import assembled
    from ..infra.modules import MODULES

    current = assembled()
    checked = 0
    missing: list[str] = []
    for spec in MODULES:
        if spec.import_path is None or (current is not None and spec.name not in current):
            continue
        module = importlib.import_module(spec.import_path)
        required = tuple(getattr(module, "REQUIRED_SERVICES", ()))
        checked += len(required)
        missing.extend(contract.path for contract in required if not contract.bound)

    if missing:
        raise RuntimeError(f"缺少服务：{', '.join(missing)}——检查组装根是否 import 到了所有者模块")
    return f"各模块声明的 {checked} 个依赖服务全部就绪"


def _probe_llm() -> str:
    """探针：LLM 配置可读、有可用提供方、体检无错误、审计与 http 服务已注册。"""
    from ..core.connection.llm import load_providers

    config = load_providers(get_settings().llm_providers_file)
    if not config.providers:
        raise RuntimeError("providers.toml 里没有可用提供方，请检查 data/config/providers.toml")
    models = sum(len(p.models) for p in config.providers)
    default = config.default_model or "未设"
    from ..service.core import audit as audit_contract
    from ..service.core import http as http_contract

    missing = [
        contract.path
        for contract in (audit_contract.recent, audit_contract.summary, http_contract.request)
        if not contract.bound
    ]
    if missing:
        raise RuntimeError(f"缺少服务：{', '.join(missing)}")
    issues = bus_core_llm_providers_check() or []
    errors = [message for level, message in issues if level == "error"]
    if errors:
        raise RuntimeError(f"LLM 配置 {len(errors)} 个错误：{errors[0]}（详情 `aris llm check`）")
    warnings = len(issues) - len(errors)
    tail = f"；{warnings} 个警告" if warnings else ""
    return f"{len(config.providers)} 个提供方 / {models} 个模型，默认 {default}{tail}"


def _probe_character() -> str:
    """探针：角色服务已注册，并报现有角色数（只读，不播种）。"""
    if not bus_character_system_prompt.bound or not bus_character_list.bound:
        raise RuntimeError("character 服务未注册")
    roles = bus_character_list() or []
    names = "、".join(str(role.get("name")) for role in roles) or "无"
    return f"{len(roles)} 个角色（{names}）"


def _start_character() -> str:
    """启动动作：确保至少有一个角色（空目录首次播种默认角色，幂等）。"""
    cid = bus_character_resolve()
    roles = bus_character_list() or []
    return f"{len(roles)} 个角色，默认 {cid}"


def _probe_behavior() -> str:
    """探针：技能服务已注册 + 进程级运行时是否已装配（v1.0 M1 上收）。

    工具注册表（``tools.execute``）、agent loop（``loop.run``）、``skills.menu``
    原先由会话对象自建，现由一份进程级运行时持有，单例归 `behavior/runtime.py`（v0.4.4 W4）；
    装配失败的原因在这里如实报错，而不是只留一条 assemble 的 warning。
    探针**只读**：用 `peek_runtime()` 看状态，不触发构建。
    """
    if not bus_behavior_skills_list.bound:
        raise RuntimeError("skills.list 未注册")
    error = assembly_error()
    if error:
        raise RuntimeError(f"behavior 运行时未装配：{error}")

    runtime = peek_runtime()
    if runtime is None:
        return "skills 服务已注册（运行时待 behavior 步骤装配）"
    skills = len(bus_behavior_skills_list() or [])
    line = f"运行时已装配：{runtime.tool_count()} 个工具 / {skills} 个技能"
    if bus_behavior_mcp_status.bound:
        info = bus_behavior_mcp_status()
        servers = info.get("servers") or {}
        if servers:
            tool_sum = sum(s.get("tools") or 0 for s in servers.values())
            line += f"；MCP {len(servers)} 个 server / {tool_sum} 个工具"
    return line


def _start_behavior() -> str:
    """启动动作：装配进程级 behavior 运行时（幂等；LLM 配置不可用时抛错按档位降级）。"""
    runtime = get_runtime()
    return f"{runtime.tool_count()} 个工具已就绪"


def _probe_data() -> str:
    """探针：``<data>/`` 分层完整性（可迁移性 D14；只读，缺失只提示）。"""
    from ..infra.paths import missing_carried

    data_dir = get_settings().data_dir
    missing = missing_carried(data_dir)
    if missing:
        return f"{data_dir}：缺 {'、'.join(missing)}（启动时创建 / 首次运行生成）"
    return f"{data_dir}：必须带的目录齐备"


def _start_data() -> str:
    """启动动作：幂等创建 ``<data>/`` 下必须带的目录（换机后拷过来就能起）。"""
    from ..infra.paths import ensure_dirs

    created = ensure_dirs(get_settings().data_dir)
    return f"新建 {', '.join(created)}" if created else "目录已齐备，无新建"


def _probe_db(init_if_missing: bool) -> str:
    """探针：数据库实例是否存在、是否在跑、有多少待执行迁移（不启动）。

    同时报可迁移性三缺口（D14）：二进制能否在本机运行、数据目录属主是否当前用户、
    端口是否被占——这些是"换机后起不来"的三个真实原因，必须在启动前说清楚。
    """
    info: dict[str, Any] = bus_store_db_status() or {}
    if not info:
        raise RuntimeError("store.db_status 未注册")
    if not info.get("runnable", True):
        raise RuntimeError(
            f"便携 PostgreSQL 在本机跑不起来：{info.get('runnable_detail')}"
            "——启动时会自动重新获取（需联网）"
        )
    if info.get("ownership_error"):
        raise RuntimeError(str(info["ownership_error"]))
    if not info.get("installed"):
        if init_if_missing:
            return f"未初始化（启动时将自动获取，需联网）@127.0.0.1:{info['port']}"
        raise RuntimeError("便携数据库尚未初始化：执行 `aris db init`")
    if not info.get("running"):
        return f"未运行（启动时将自启）@127.0.0.1:{info['port']}；角色 {info.get('user')}"
    pending = len(info.get("pending_migrations") or [])
    return f"PG 运行中 @127.0.0.1:{info['port']}；角色 {info.get('user')}；待执行迁移 {pending} 条"


def _start_db(autostart: bool, init_if_missing: bool) -> str:
    """启动动作：确保数据库可用（缺则自建）并应用迁移。"""
    info: dict[str, Any] = (
        bus_store_start(autostart=autostart, init_if_missing=init_if_missing) or {}
    )
    if not info:
        raise RuntimeError("store.start 未注册")
    if info.get("created"):
        origin = "本次自建并自启"
    elif info.get("started_by_serve"):
        origin = "本次自启"
    elif info.get("running_before"):
        origin = "复用已在运行的实例"
    else:
        origin = "已就绪"
    migrations = len(info.get("migrations") or [])
    return (
        f"PG @127.0.0.1:{info['port']}（{origin}，角色 {info.get('user')}）；"
        f"应用迁移 {migrations} 条"
    )


def _probe_embed() -> str:
    """探针：embedding 配置与预热状态（不触发加载）。"""
    dimension = bus_store_embed_dimension()
    state: dict[str, Any] = bus_store_embed_status() or {}
    return f"{dimension} 维；{state.get('detail', state.get('status', 'idle'))}"


def _start_embed() -> str:
    """启动动作：后台预热 embedding（立即返回，不等加载完）。"""
    state: dict[str, Any] = bus_store_embed_preload() or {}
    if not state:
        raise RuntimeError("store.embed_preload 未注册")
    return f"{state.get('detail', '')}（后台预热，不阻塞启动）"


def _probe_knowledge() -> str:
    """探针：知识库开关与文档/块计数（库不可用时抛错，不静默降级）。

    PG 未运行时不算失败——真实启动时 store.db 会先把它拉起来，故此处只报
    「待数据库启动后建表」，否则 dry-run 会误报一片红。
    """
    info: dict[str, Any] = bus_knowledge_status() or {}
    if not info:
        raise RuntimeError("knowledge.status 未注册")
    if not info.get("enabled", True):
        return "已关闭（data/config/knowledge.toml: enabled=false）"
    db: dict[str, Any] = bus_store_db_status() or {}
    if not db.get("running"):
        return "待数据库启动后建表（PG 未运行）"
    if info.get("error"):
        raise RuntimeError(str(info["error"]))
    return f"{info.get('docs', 0)} 文档 / {info.get('chunks', 0)} 块"


def _probe_memory() -> str:
    """探针：记忆库数量与状态（PG 未运行不算失败，与知识库同口径）。

    记忆库是「一个库一个 schema（full）/ 一个文件（lite）」，**首次启动不建任何库**；
    没有库是正常的 `uninitialized`，不是错误。
    """
    info: dict[str, Any] = bus_memory_status() or {}
    if not info:
        raise RuntimeError("memory.status 未注册")
    if not info.get("enabled", True):
        return "已关闭（data/config/modules.toml: memory = false）"
    if info.get("error"):
        return f"降级：{info['error']}"
    libraries = info.get("libraries", 0)
    if not libraries:
        return "尚无记忆库（创建角色时选择新建 / 复用）"
    bound = info.get("bound", 0)
    return f"{libraries} 个库，{bound} 个角色已绑定"


def _start_memory() -> str:
    """启动动作：按各角色绑定打开记忆库（幂等）。

    只打开**已被角色绑定**的库，不遍历全部库、不做全量迁移——避免启动期长事务
    （MEMORY.md §10「迁移时机」）。
    """
    return str(bus_memory_start() or "")


def _start_knowledge() -> str:
    """启动动作：建表 / 建索引 / 统计（幂等）。"""
    info: dict[str, Any] = bus_knowledge_start() or {}
    if not info:
        raise RuntimeError("knowledge.start 未注册")
    if not info.get("enabled", True):
        return "已关闭（data/config/knowledge.toml: enabled=false）"
    return f"{info.get('docs', 0)} 文档 / {info.get('chunks', 0)} 块，索引已就绪"


def _probe_inference() -> str:
    """探针：本地推理模块的目录与运行时状态（只读，不下载、不安装、不加载）。

    模块没装时 `call` 按三态降级返回 None（预期降级，不报错）。
    """
    info: dict[str, Any] = bus_inference_status() or {}
    if not info:
        return "未装配（模块 inference 已关闭）"
    runtime = info.get("runtime") or {}
    models = info.get("models") or {}
    cpu = info.get("cpu") or {}
    runtime_text = (
        f"运行时 {runtime.get('entries', 0)} 个"
        if runtime.get("exists")
        else "运行时未安装（首次使用本地模型时安装）"
    )
    models_text = f"模型 {models.get('entries', 0)} 个" if models.get("exists") else "模型目录空"
    cores = cpu.get("cores", 0)
    threads = cpu.get("threads", 0)
    return f"{runtime_text}；{models_text}；CPU {cores} 核 / {threads} 线程"


def _probe_webui() -> str:
    """探针：监听端口是否可用（被占用即抛错，交由档位处理）。"""
    info: dict[str, Any] = bus_webui_probe() or {}
    if not info:
        raise RuntimeError("webui.probe 未注册")
    if not info.get("available", False):
        raise RuntimeError(
            f"端口 {info.get('host')}:{info.get('port')} 已被占用"
            "（可能已有 `aris web` / `aris serve` 在运行）"
        )
    mode = "免鉴权：仅本机" if info.get("warning") else "已配密码"
    return f"http://{info['host']}:{info['port']}（{mode}）"


def _start_webui() -> str:
    """启动动作：拉起 WebUI（**阻塞**，直到 Ctrl-C）。"""
    return str(bus_webui_start() or "")


def _stop_webui() -> object:
    """收尾动作：WebUI 自停（uvicorn 阻塞在 start 里，返回即已停）。"""
    return None


def build_steps(config: ServeConfig) -> list[ServeStep]:
    """按配置生成步骤表（列表顺序 = 启动顺序）。"""
    from .policy import decide_startup

    decision = decide_startup(config.startup_mode)
    # PG 待用时知识库只做探针（"待数据库启动后建表"），不因缺库报启动失败
    knowledge_start = _start_knowledge if decision.pg else None
    deferred = {
        "store.db": "" if decision.pg else decision.reasons.get("pg", "待用"),
        "store.embed": "" if decision.embed else decision.reasons.get("embed", "待用"),
        "memory": "" if decision.memory else decision.reasons.get("memory", "待用"),
    }
    return [
        ServeStep("services", "services", _probe_services, level="fatal"),
        ServeStep("data", "data", _probe_data, start=_start_data),
        ServeStep("core", "core.llm", _probe_llm),
        ServeStep("character", "character", _probe_character, start=_start_character),
        ServeStep("behavior", "behavior", _probe_behavior, start=_start_behavior),
        ServeStep(
            "store.db",
            "store.db",
            lambda: _probe_db(True),
            level="required",
            start=lambda: _start_db(True, True),
            stop=lambda: bus_store_stop(only_self_started=True),
            deferred_reason=deferred["store.db"],
        ),
        ServeStep(
            "store.embed",
            "store.embed",
            _probe_embed,
            start=_start_embed,
            deferred_reason=deferred["store.embed"],
        ),
        ServeStep(
            "knowledge",
            "knowledge",
            _probe_knowledge,
            start=knowledge_start,
            needs=("store.db",),
        ),
        ServeStep(
            "memory",
            "memory",
            _probe_memory,
            start=_start_memory,
            needs=("store.db",),
            deferred_reason=deferred["memory"],
        ),
        ServeStep("inference", "inference", _probe_inference),
        ServeStep(
            "autorun",
            "autorun",
            _probe_autorun,
            start=_start_autorun,
            needs=("store.db",),
            stop=_stop_autorun,
        ),
        ServeStep(
            "platforms",
            "platforms",
            _probe_platforms,
            start=_start_platforms,
            needs=("behavior",),
            resident=True,
            stop=_stop_platforms,
        ),
        ServeStep(
            "webui",
            "webui",
            _probe_webui,
            start=_start_webui,
            blocks=True,
            resident=True,
            stop=_stop_webui,
        ),
    ]


__all__ = ["ServeStep", "build_steps"]


def _probe_platforms() -> str:
    """探针：各账号连接状态（§4.4 六档状态机摘要；optional 步骤）。"""
    accounts: list[dict[str, Any]] = bus_platforms_status() or []
    if not accounts:
        return "无账号（data/config/platforms.toml 未配置 [[accounts]]）"
    connected = sum(1 for a in accounts if a.get("status") == "connected")
    line = f"{len(accounts)} 个账号，{connected} 已连接"
    bad = [
        f"{a.get('id')}({a.get('status')})"
        for a in accounts
        if a.get("status") in ("reauth_required", "failed")
    ]
    if bad:
        line += f"；需处理 {len(bad)} 个（{'、'.join(bad)}）"
    return line


def _start_platforms() -> None:
    """启动全部启用账号（manager 内账号级隔离；失败不阻塞）。"""
    bus_platforms_start()


def _stop_platforms() -> None:
    """优雅停机（先停入站再 flush 出站；等待逻辑在 platforms.stop 内部）。"""
    bus_platforms_stop()


def _probe_autorun() -> str:
    """探针：autorun 调度器契约已绑定（只读）。"""
    if not bus_autorun_status.bound:
        raise RuntimeError("autorun 未装配")
    state = bus_autorun_status()
    return f"{state['enabled_tasks']} 个启用任务"


def _start_autorun() -> str:
    """启动调度器并按 PG 单表重建触发器。"""
    count = bus_autorun_start()
    return f"已重建 {count} 个触发器"


def _stop_autorun() -> None:
    """停调度器（幂等）。"""
    bus_autorun_stop()
