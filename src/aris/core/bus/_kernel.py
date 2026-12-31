"""类型化总线内核：服务契约、事件契约、绑定表与生命周期。

路径由「声明模块相对 `aris.core.bus` 的 dotted 路径 + 函数名」自动派生，
不允许手写服务名。代码里只出现 `bus` / `Service` / `Event` 等中性词。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from time import monotonic
from types import TracebackType
from typing import Any, cast

from loguru import logger

from .. import audit

_PACKAGE_PREFIX = "aris.service"
_SENTINEL = object()

_lock = threading.RLock()
_bindings: dict[str, object] = {}
_subscribers: dict[str, list[Callable[..., None]]] = {}
_assembled: frozenset[str] | None = None


@dataclass(frozen=True)
class ServiceInfo:
    """一条服务契约的诊断信息（`services()` 的返回项）。"""

    path: str
    owner: str
    bound: bool


class BusError(RuntimeError):
    """总线契约与绑定错误的统一基类（保留 RuntimeError 兼容）。"""

    code: str = "bus.error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


class ContractPathError(BusError):
    """契约声明路径非法或不在契约包内。"""

    code = "bus.contract.path"


class DuplicateContract(BusError):
    """同一契约路径重复声明。"""

    code = "bus.contract.duplicate"


class BindingConflict(BusError):
    """契约已绑定其他实现，拒绝覆盖。"""

    code = "bus.service.binding_conflict"


class OverrideError(BusError):
    """测试覆盖上下文使用非法。"""

    code = "bus.service.override_error"


class ServiceMissing(BusError):
    """服务契约未绑定（直接调用未绑定的契约时抛出）。"""

    code = "bus.service.missing"

    def __init__(self, path: str, owner: str, assembled: frozenset[str] | None) -> None:
        self.path = path
        self.owner = owner
        self.assembled = assembled
        self.state = _missing_state(owner, assembled)
        hint = "检查 serve.assemble() 是否装配并绑定了该契约；可选能力先判断 .bound"
        super().__init__(f"服务契约 {path} 未绑定（提供模块 {owner}；{self.state}）；{hint}")


def _missing_state(owner: str, assembled: frozenset[str] | None) -> str:
    """按归属模块与本次装配集合给出缺项状态说明。"""
    if assembled is None:
        return "尚未装配（未调用 serve.assemble()）"
    if owner in ("core", "system"):
        return "模块已装配但契约未绑定"
    from ...infra.modules import MODULES

    known = {spec.name for spec in MODULES}
    if owner not in known:
        return "归属模块未知"
    if owner not in assembled:
        return "模块已关闭"
    return "模块已装配但契约未绑定"


def _same_target(old: object, new: object) -> bool:
    """两个可调用对象是否指向同一实现（bound method 每次访问都是新对象）。"""
    if old is new:
        return True
    return (
        getattr(old, "__self__", _SENTINEL) is getattr(new, "__self__", _SENTINEL)
        and (getattr(old, "__func__", _SENTINEL) is getattr(new, "__func__", _SENTINEL))
        and getattr(old, "__func__", None) is not None
    )


def _contract_path(fn: Callable[..., Any]) -> tuple[str, str]:
    """由声明模块与函数名派生契约路径；返回 (路径, 归属模块)。"""
    module = getattr(fn, "__module__", "") or ""
    if module == _PACKAGE_PREFIX:
        relative = ""
    elif module.startswith(_PACKAGE_PREFIX + "."):
        relative = module[len(_PACKAGE_PREFIX) + 1 :]
    else:
        raise ContractPathError(
            f"契约 {fn.__name__} 必须声明在 {_PACKAGE_PREFIX} 包内（当前模块 {module}）"
        )
    if not relative:
        raise ContractPathError(f"契约 {fn.__name__} 必须声明在 {_PACKAGE_PREFIX} 的子模块中")
    path = f"{relative}.{fn.__name__}"
    if path != path.lower():
        raise ContractPathError(f"契约路径必须全小写：{path}")
    owner = path.split(".", 1)[0]
    return path, owner


class Service[**P, R]:
    """一个类型化服务契约：可调用、可绑定实现、可临时覆盖。"""

    def __init__(self, fn: Callable[P, R]) -> None:
        self.path, self.owner = _contract_path(fn)
        self.__name__ = fn.__name__
        self.__doc__ = fn.__doc__
        self.__module__ = fn.__module__
        with _lock:
            existing = _declared.get(self.path)
            if existing is not None and existing is not self:
                raise DuplicateContract(f"服务契约路径重复声明：{self.path}")
            _declared[self.path] = self

    @property
    def bound(self) -> bool:
        """该契约当前是否已绑定实现（可选能力判断用）。"""
        with _lock:
            return self.path in _bindings

    def bind(self, impl: Callable[P, R]) -> None:
        """绑定实现；同一实现重复绑定幂等，不同实现抛错（测试用 override）。"""
        with _lock:
            existing = _bindings.get(self.path, _SENTINEL)
            if existing is not _SENTINEL and existing is not impl:
                if _same_target(existing, impl):
                    return
                raise BindingConflict(
                    f"服务契约 {self.path} 已绑定其他实现，拒绝静默覆盖；测试请使用 .override"
                )
            _bindings[self.path] = impl

    def override(self, impl: Callable[P, R]) -> AbstractContextManager[None]:
        """仅测试使用的上下文管理器：临时替换实现，退出时恢复原绑定。"""
        return _Override(self.path, impl)

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R:
        with _lock:
            impl = _bindings.get(self.path)
            current = _assembled
        if impl is None:
            raise ServiceMissing(self.path, self.owner, current)
        start = monotonic()
        try:
            result = cast(Callable[P, R], impl)(*args, **kwargs)
        except Exception:
            audit.audit_call(self.path, monotonic() - start, ok=False)
            raise
        audit.audit_call(self.path, monotonic() - start)
        return result


class Event[**P]:
    """一个类型化事件契约：同步发布，订阅去重，异常隔离。"""

    def __init__(self, fn: Callable[P, None]) -> None:
        self.path, self.owner = _contract_path(fn)
        self.__name__ = fn.__name__
        self.__doc__ = fn.__doc__
        self.__module__ = fn.__module__
        with _lock:
            existing = _declared.get(self.path)
            if existing is not None and existing is not self:
                raise DuplicateContract(f"事件契约路径重复声明：{self.path}")
            _declared[self.path] = self

    def subscribe(self, handler: Callable[P, None]) -> None:
        """订阅事件；同一个 handler 对同一事件只订阅一次。"""
        with _lock:
            handlers = _subscribers.setdefault(self.path, [])
            if any(_same_target(existing, handler) for existing in handlers):
                return
            handlers.append(cast(Callable[..., None], handler))

    def emit(self, *args: P.args, **kwargs: P.kwargs) -> None:
        """同步发布事件；订阅者异常逐条隔离并记 warning，不影响其他订阅者与发布方。"""
        with _lock:
            handlers = list(_subscribers.get(self.path, ()))
        start = monotonic()
        ok = True
        for handler in handlers:
            try:
                handler(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 —— 单个订阅者异常不影响其他订阅者
                ok = False
                logger.warning(f"事件 {self.path} 的处理器 {handler!r} 异常：{exc}")
        audit.audit_event(
            self.path,
            monotonic() - start,
            ok=ok,
            detail=f"subscribers={len(handlers)}",
        )


class _Override(AbstractContextManager[None]):
    """`Service.override` 的上下文管理器实现。"""

    def __init__(self, path: str, impl: object) -> None:
        self.path = path
        self.impl = impl
        self._previous: object = _SENTINEL
        self._had_previous = False
        self._entered = False

    def __enter__(self) -> None:
        if self._entered:
            raise OverrideError("override 上下文不可重复进入")
        with _lock:
            self._had_previous = self.path in _bindings
            self._previous = _bindings.get(self.path, _SENTINEL)
            _bindings[self.path] = self.impl
            self._entered = True

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        with _lock:
            self._entered = False
            if self._had_previous:
                _bindings[self.path] = self._previous
            else:
                _bindings.pop(self.path, None)


_declared: dict[str, Service[Any, Any] | Event[Any]] = {}


def service[**P, R](fn: Callable[P, R]) -> Service[P, R]:
    """把一个类型化函数声明为服务契约。"""
    return Service(fn)


def event[**P](fn: Callable[P, None]) -> Event[P]:
    """把一个类型化函数声明为事件契约。"""
    return Event(fn)


def reset() -> None:
    """重置运行期状态：清空全部绑定、订阅与装配集合（不动静态契约声明）。"""
    global _assembled
    with _lock:
        _bindings.clear()
        _subscribers.clear()
        _assembled = None


def set_assembled(modules: frozenset[str] | None) -> None:
    """注入本次实际装配的模块集合（None = 尚未装配）。"""
    global _assembled
    with _lock:
        _assembled = None if modules is None else frozenset(modules)


def assembled() -> frozenset[str] | None:
    """本次实际装配的模块集合（None = 尚未装配）。"""
    with _lock:
        return _assembled


def services() -> list[ServiceInfo]:
    """列出全部已声明的服务契约及其提供模块与绑定状态。"""
    with _lock:
        return [
            ServiceInfo(path=path, owner=owner, bound=path in _bindings)
            for path, owner in sorted(
                (item.path, item.owner) for item in _declared.values() if isinstance(item, Service)
            )
        ]


__all__ = [
    "BindingConflict",
    "BusError",
    "ContractPathError",
    "DuplicateContract",
    "Event",
    "OverrideError",
    "Service",
    "ServiceInfo",
    "ServiceMissing",
    "assembled",
    "event",
    "reset",
    "service",
    "services",
    "set_assembled",
]
