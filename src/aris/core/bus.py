"""跨模块通讯总线 CMCB（bus）：服务注册表 + 事件总线。

所有模块间通讯（同步调用 / 事件广播）统一经过这里，达成：
1. **解耦**：模块间不直接 import，只通过 `core.call` / `core.emit` 交互，
   后期加模块（auto 定时任务等）不必彼此引用。
2. **可观测**：每次调用/事件记入审计（core.audit），供调试与将来 WebUI 查询。
3. **健壮性**：服务不存在返回可读错误 + 模糊建议；审计失败不影响业务调用。

命名规范（`module.service` / `module.event` 两级）：
- 服务：`llm.stream`、`tools.execute`、`loop.run`
- 事件：`memory.saved`、`voice.ready`（规划）

调用方用 `from aris.core import call, emit, provide, subscribe`。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from difflib import get_close_matches
from time import monotonic
from typing import Any

from loguru import logger

from . import audit

# 已注册的服务：服务名 → 可调用对象
_services: dict[str, Callable[..., Any]] = {}
_services_lock = threading.Lock()

# 已订阅的事件：事件名 → 处理器列表
_subscribers: dict[str, list[Callable[[Any], None]]] = {}
_subscribers_lock = threading.Lock()

# 服务不存在时的模糊匹配建议参数（给出最相近的已注册目标）
_MATCH_SUGGESTIONS = 3
_MATCH_CUTOFF = 0.5

# core 常驻域：这些前缀的服务由 core 自身提供，缺了就是装配 bug（不按模块降级）
CORE_SERVICE_PREFIXES = frozenset({"llm", "audit", "http", "config"})

# 本次实际装配的模块名集合；None = 没跑过装配（保守退回「miss 一律 None」）
_assembled: frozenset[str] | None = None


def _same_target(old: Callable[..., Any], new: Callable[..., Any]) -> bool:
    """两个注册项是否指向同一实现（bound method 每次访问都是新对象）。"""
    if old is new:
        return True
    return getattr(old, "__self__", object()) is getattr(new, "__self__", None) and getattr(
        old, "__func__", None
    ) is getattr(new, "__func__", None)


def provide(service: str, fn: Callable[..., Any]) -> None:
    """注册一个服务（同步调用，可有返回值）。

    重名注册时覆盖旧实现并记警告（幂等重注册场景：模块重载/热替换）。
    """
    with _services_lock:
        # 同一实现重复注册是幂等的（组装根与 CLI 入口都会调模块 register()），不吵
        if service in _services and not _same_target(_services[service], fn):
            logger.warning(f"服务 {service} 被重复注册，覆盖旧实现")
        _services[service] = fn


def has_service(service: str) -> bool:
    """检查某服务是否已注册（供启动自检等场景使用）。"""
    with _services_lock:
        return service in _services


def services() -> list[str]:
    """列出全部已注册服务名（供 `aris serve` 启动清单 / 自检展示）。"""
    with _services_lock:
        return sorted(_services)


def set_assembled(modules: frozenset[str] | None) -> None:
    """注入本次实际装配的模块名集合（由 `serve.assemble()` 调用）。

    `None` = 没跑过装配（脚本 / 测试的保守模式）：miss 一律返回 None。
    """
    global _assembled
    with _services_lock:
        _assembled = None if modules is None else frozenset(modules)


def assembled() -> frozenset[str] | None:
    """本次实际装配的模块名集合（None = 没跑过 assemble）。"""
    with _services_lock:
        return _assembled


def service_owner(service: str) -> str | None:
    """按服务名前缀反查归属模块（用 infra.modules 的 ModuleSpec.services）。"""
    from ..infra.modules import MODULES

    for spec in MODULES:
        for prefix in spec.services:
            if service.startswith(prefix):
                return spec.name
    return None


def call(service: str, *args: Any, **kwargs: Any) -> Any:
    """调用一个已注册的服务，返回其返回值。

    服务不存在时按三态分级（见 docs/process/v1.0.0-plan.md §3.7）：
    归属模块本次没装配 → debug + None；已装配 / core 常驻域 / 前缀拼错 →
    抛 `ServiceMissing`。执行抛异常时记审计（ok=False）后原样抛出。
    """
    with _services_lock:
        fn = _services.get(service)
        current = _assembled
    if fn is None:
        _missing_service(service, current)
        return None
    start = monotonic()
    try:
        result = fn(*args, **kwargs)
        audit.audit_call(service, monotonic() - start)
        return result
    except Exception:
        audit.audit_call(service, monotonic() - start, ok=False)
        raise


def subscribe(event: str, handler: Callable[[Any], None]) -> None:
    """订阅一个事件：事件发布时同步调用 handler(payload)。"""
    with _subscribers_lock:
        _subscribers.setdefault(event, []).append(handler)


def emit(event: str, payload: Any = None) -> None:
    """发布一个事件：同步调用所有订阅者。

    无订阅者时静默丢弃（事件是松耦合通知，不强求必须有接收方）。
    单个订阅者抛异常不影响其他订阅者（宽容降级）。
    """
    with _subscribers_lock:
        handlers = list(_subscribers.get(event, ()))
    if not handlers:
        return
    start = monotonic()
    try:
        for handler in handlers:
            try:
                handler(payload)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"事件 {event} 的处理器 {handler.__name__} 异常: {e}")
        audit.audit_event(event, monotonic() - start)
    except Exception:  # noqa: BLE001
        audit.audit_event(event, monotonic() - start, ok=False)


def query_recent(limit: int | None = None) -> list[audit.AuditRecord]:
    """查询最近审计流水（新→旧）；limit 缺省用配置值。"""
    return audit.query_recent(limit=limit)


def query_summary() -> dict[str, Any]:
    """查询聚合统计（按目标合并）。"""
    return audit.query_summary()


class ServiceMissing(RuntimeError):
    """必需的总线服务未注册（归属模块已装配 / core 常驻域 / 前缀拼错）。"""

    def __init__(
        self,
        service: str,
        owner: str | None = None,
        suggestions: list[str] | None = None,
    ) -> None:
        self.service = service
        self.owner = owner
        self.suggestions = suggestions or []
        hint = f"，是不是想调用: {', '.join(self.suggestions)}" if self.suggestions else ""
        where = f"（归属模块 {owner}）" if owner else ""
        super().__init__(f"服务 {service} 未注册{where}{hint}")


def _missing_service(service: str, current: frozenset[str] | None) -> None:
    """按三态处理「服务不存在」：预期降级记 debug，装配 bug 抛错。"""
    if current is None:
        # 没跑过装配：保守模式，维持旧的宽容语义
        _report_missing("服务", service, list(_services))
        return
    prefix = service.split(".", 1)[0]
    owner = service_owner(service)
    suggestions = get_close_matches(
        service, list(_services), n=_MATCH_SUGGESTIONS, cutoff=_MATCH_CUTOFF
    )
    if owner is None:
        # 前缀属于 core 常驻域（llm / audit / http）或根本不存在（拼错）：
        # 这两种都是装配 bug，不能按「模块没装」降级
        raise ServiceMissing(service, owner, suggestions)
    if owner not in current:
        # 归属模块本次没装配（开关关 / --skip / --only）
        logger.debug(f"服务 {service} 未装配（模块 {owner or prefix}），按预期降级返回 None")
        return
    raise ServiceMissing(service, owner, suggestions)


def _report_missing(kind: str, target: str, known: list[str]) -> None:
    """记录「目标不存在」日志，并给出最相近的已注册目标作为提示。"""
    close = get_close_matches(target, known, n=_MATCH_SUGGESTIONS, cutoff=_MATCH_CUTOFF)
    hint = f"，是不是想调用: {', '.join(close)}" if close else ""
    logger.error(f"{kind} {target} 未注册{hint}")


def _audit_recent(limit: int | None = None) -> list[audit.AuditRecord]:
    """审计流水查询（新→旧）；limit 缺省用配置值。"""
    return audit.query_recent(limit=limit)


def _audit_summary() -> dict[str, Any]:
    """审计聚合统计（按目标合并）。"""
    return audit.query_summary()


# 审计查询注册为总线服务：常驻服务（WebUI）统一经 core.call 获取，
# 与 llm.* / skills.* 服务保持同一调用口径
provide("audit.recent", _audit_recent)
provide("audit.summary", _audit_summary)
