"""工具注册表：统一登记工具的执行函数与 schema。

来源分三类（AGENTS.md §6 CMCB）：
- behavior 自家内置工具：`tools.register_builtin_tools` 直接登记；
- 技能工具：SkillManager 激活时登记；
- 业务模块声明的 agent 工具：模块经 `<模块名>.ai_tools` 总线服务给出
  `ToolSpec` 清单，`register_declared_tools` 在装配时探询收编——工具的 fn
  本身不上总线，总线只传声明（契约见 `core/tools.py`）；
- **动态工具**（如 mcp 模块供的远端 MCP 工具，列表会变）：经总线服务
  `sync_generation` 做**世代同步**——旧代（同 owner）全量卸下 ↔ 新代
  全量登记，新代校验失败保旧代（dsh 验证过的两相式，避免工具面空窗）。

执行失败宽容降级：返回错误文本给模型消化，不抛到 UI（设计哲学第 3 条）。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from loguru import logger

from aris.core.connection.llm.message import ToolDefinition
from aris.core.tools import (
    ERROR_BAD_ARGUMENTS,
    ERROR_NOT_REGISTERED,
    ERROR_TIMEOUT,
    ERROR_TOOL_ERROR,
    ToolContext,
    ToolFn,
    ToolResult,
    ToolSpec,
)

# 声明契约后缀：模块 provide("<模块名>.ai_tools", fn)，fn 返回 list[ToolSpec]
DECLARATION_SUFFIX = ".ai_tools"


@dataclass
class RegisteredTool:
    """注册表里的一项：定义（给 LLM 看）+ 执行函数。

    needs_context：工具是否需要对话上下文（由 agent loop 拼好文本注入
        `_context` 关键字，如 http_request 的 URL 来源校验）。
    owner：提供方模块名（"" = behavior 内置），供 WebUI 工具页展示与开关。
    enabled：模型可见性（False 时 `definitions()` 过滤，不进请求工具面；
        执行侧 fn 的降级文案仍在，手动调用可读取），来源见 ToolSpec。
    """

    definition: ToolDefinition
    fn: ToolFn
    needs_context: bool = False
    owner: str = ""
    enabled: bool = True
    concurrency_safe: bool = False
    read_only: bool = False
    timeout_s: int | None = None
    max_result_chars: int | None = None
    # 按上下文决定可见性（None=总是可见）；执行授权仍由 execute 的闸门负责
    is_enabled: Callable[[ToolContext | None], bool] | None = None


class ToolRegistry:
    """工具注册表：name → RegisteredTool。"""

    def __init__(self, *, disabled: set[str] | None = None) -> None:
        # tools.toml 的 [disabled].tools：注册时就定 enabled（装配后不可热改）
        self._disabled = set(disabled or ())
        self._tools: dict[str, RegisteredTool] = {}
        # 登记表锁：mcp 的世代同步发生在 **mcp owner 线程**，agent loop 在主线程
        # 读 —— 同一把 RLock 保证整表/单条互不撕裂（RLock 允许嵌套 register）。
        self._lock = threading.RLock()
        # 声明探询失败的提供方清单：[(provider 服务名, 错误摘要)]。
        # 每轮 `register_declared_tools` 重置；WebUI 工具页据此醒目展示
        # 「声明了但没收编上」的条目（日志是时间线，这里是状态面）。
        self.declaration_failures: list[tuple[str, str]] = []

    def register(
        self,
        name: str,
        *,
        description: str,
        parameters: dict,
        fn: ToolFn,
        needs_context: bool = False,
        owner: str = "",
        enabled: bool = True,
        concurrency_safe: bool = False,
        read_only: bool = False,
        timeout_s: int | None = None,
        max_result_chars: int | None = None,
        is_enabled: Callable[[ToolContext | None], bool] | None = None,
    ) -> None:
        """登记一个工具（持锁）。重名时记 warning 后覆盖（后注册优先）。"""
        with self._lock:
            if name in self._tools:
                logger.warning(
                    f"工具 {name} 重名注册（{owner or 'behavior 内置'} 覆盖 "
                    f"{self._tools[name].owner or 'behavior 内置'} 的旧定义）"
                )
            # tools.toml 关闭项优先（声明方给的 enabled 只是默认）
            visible = enabled and name not in self._disabled
            self._tools[name] = RegisteredTool(
                definition=ToolDefinition(
                    name=name, description=description, parameters=parameters
                ),
                fn=fn,
                needs_context=needs_context,
                owner=owner,
                enabled=visible,
                concurrency_safe=concurrency_safe,
                read_only=read_only,
                timeout_s=timeout_s,
                max_result_chars=max_result_chars,
                is_enabled=is_enabled,
            )

    def register_spec(self, spec: ToolSpec) -> None:
        """收编一条业务模块的工具声明；非法声明抛 ValueError（探询层负责降级）。"""
        if not isinstance(spec.name, str) or not spec.name.strip():
            raise ValueError("工具声明缺少合法 name")
        if not callable(spec.fn):
            raise ValueError(f"工具 {spec.name} 的 fn 不可调用")
        if not isinstance(spec.parameters, dict):
            raise ValueError(f"工具 {spec.name} 的 parameters 不是对象")
        self.register(
            spec.name,
            description=spec.description,
            parameters=spec.parameters,
            fn=spec.fn,
            needs_context=spec.needs_context,
            owner=spec.owner,
            enabled=spec.enabled,
            concurrency_safe=spec.concurrency_safe,
            read_only=spec.read_only,
            timeout_s=spec.timeout_s,
            max_result_chars=spec.max_result_chars,
            is_enabled=spec.is_enabled,
        )

    @property
    def disabled(self) -> set[str]:
        """tools.toml 关闭项（注册时的快照）。"""
        return set(self._disabled)

    def names(self) -> list[str]:
        """已登记的工具名（含 disabled）。"""
        with self._lock:
            return list(self._tools)

    def items(self) -> list[RegisteredTool]:
        """全部登记项（按注册顺序，含 disabled），供 CLI / WebUI 工具页枚举。"""
        with self._lock:
            return list(self._tools.values())

    def get_info(self, name: str) -> RegisteredTool | None:
        """按名查工具注册项（含 concurrency_safe / read_only 等），无则 None。"""
        with self._lock:
            return self._tools.get(name)

    def definitions(self, context: ToolContext | None = None) -> list[ToolDefinition]:
        """返回**模型可见**的工具定义（按注册顺序），供请求携带。

        disabled 的工具不进请求工具面（`ToolSpec.enabled` 契约）；
        带 `is_enabled` 的再按本轮上下文判定（如未初始化记忆库时不暴露记忆工具）。
        """
        allowed = (
            set(context.allowed_tools)
            if isinstance(context, ToolContext) and context.allowed_tools
            else set()
        )
        with self._lock:
            return [
                t.definition
                for t in self._tools.values()
                # 维护调用的白名单工具即使 enabled=False 也声明出来:
                # 依赖模型「调用未声明工具」不可靠(S7 §工具面的备选方案)
                if (t.enabled or t.definition.name in allowed)
                and (t.is_enabled is None or t.is_enabled(context))
            ]

    def sync_generation(self, specs: Sequence[ToolSpec], *, owner: str) -> dict[str, int]:
        """世代同步（持锁）：旧代（同 ``owner``）全量卸下 ↔ 新代全量登记。

        两相式纪律：**先整体校验新代**，任何一条非法就整代拒绝、旧代原样保留
        （工具面不空窗）；都合法才卸旧装新。返回 `{"registered": n,
        "unregistered": m}`。供动态工具提供方（mcp）经注入回调调用
        总线服务调用——server 断线把它的工具撤下，`tools/list_changed` 换新目录。
        """
        with self._lock:
            for spec in specs:
                if (
                    not isinstance(spec.name, str)
                    or not spec.name.strip()
                    or not callable(spec.fn)
                    or not isinstance(spec.parameters, dict)
                ):
                    raise ValueError(f"新代存在非法声明：{spec!r}")
            old = {k: v for k, v in self._tools.items() if v.owner == owner}
            for name in old:
                del self._tools[name]
            try:
                for spec in specs:
                    self.register_spec(spec)
            except Exception:
                for name, tool in old.items():
                    self._tools[name] = tool
                raise
            return {"registered": len(specs), "unregistered": len(old)}

    def execute(
        self,
        name: str,
        arguments: dict,
        *,
        context: ToolContext | str | None = None,
        tool_timeout_s: int = 120,
        tool_result_max_chars: int = 20000,
    ) -> ToolResult:
        """执行工具，返回统一 ToolResult（§3.9：出错不抛给模型，不整轮失败）。

        timeout：per-tool timeout_s > 全局 tool_timeout_s；0=不限。
        截断：per-tool max_result_chars > 全局 tool_result_max_chars；0=不截断。
        超时作为工具结果返回（error_code=timeout），不整轮挂。

        作用域闸门（维护调用）：`context.allowed_tools` 非空时，名单外的工具
        **直接拒绝、不执行**；名单内的工具越过 `tools.toml` 的关闭检查。
        闸门只管执行，不改 `definitions()`——请求里的工具面保持稳定（缓存前缀不破）。
        """
        allowed_tools = context.allowed_tools if isinstance(context, ToolContext) else None
        scoped = allowed_tools is not None
        if allowed_tools is not None and name not in allowed_tools:
            logger.warning(f"工具 {name} 不在本轮允许集内，拒绝执行")
            return ToolResult(
                ok=False,
                content=f"[工具 {name} 本轮不可用]",
                error_code=ERROR_NOT_REGISTERED,
            )
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                ok=False, content=f"[工具 {name} 未注册]", error_code=ERROR_NOT_REGISTERED
            )
        if not scoped and name in self._disabled:
            logger.warning(f"工具 {name} 已在 tools.toml 关闭，拒绝执行")
            return ToolResult(
                ok=False, content=f"[工具 {name} 已关闭]", error_code=ERROR_NOT_REGISTERED
            )

        # 解析 effective timeout / truncation（per-tool > 全局）
        eff_timeout = tool.timeout_s if tool.timeout_s is not None else tool_timeout_s
        eff_max_chars = (
            tool.max_result_chars if tool.max_result_chars is not None else tool_result_max_chars
        )

        # 子线程执行 + 超时中止（§3.9：超时作为工具结果返回，不整轮挂）
        result_box: list[ToolResult] = []

        def _run_fn() -> None:
            try:
                if tool.needs_context:
                    # 兼容旧调用方：传纯字符串 = 只有对话文本（http_request 的词面校验）
                    _ctx = (
                        context
                        if isinstance(context, ToolContext)
                        else ToolContext(conversation=context or "")
                    )
                    raw = tool.fn(**arguments, _context=_ctx)
                else:
                    raw = tool.fn(**arguments)
                if isinstance(raw, ToolResult):
                    # 工具契约允许直接返回统一 ToolResult（如 send_message 的失败回执）
                    result_box.append(raw)
                else:
                    text = self._stringify(raw)
                    result_box.append(ToolResult(ok=True, content=text))
            except TypeError as e:
                result_box.append(
                    ToolResult(
                        ok=False,
                        content=f"[工具 {name} 参数不匹配: {e}]",
                        error_code=ERROR_BAD_ARGUMENTS,
                    )
                )
            except Exception as e:  # noqa: BLE001 —— 工具实现错误统一降级
                result_box.append(
                    ToolResult(
                        ok=False,
                        content=f"[工具 {name} 执行失败: {e}]",
                        error_code=ERROR_TOOL_ERROR,
                    )
                )

        if eff_timeout and eff_timeout > 0:
            worker = threading.Thread(target=_run_fn, daemon=True)
            worker.start()
            worker.join(timeout=eff_timeout)
            if worker.is_alive():
                # 超时：不等子线程结束（daemon），返回 timeout 结果
                logger.warning(f"工具 {name} 超时（{eff_timeout}s），返回 timeout")
                return ToolResult(
                    ok=False,
                    content=f"[工具 {name} 执行超时（{eff_timeout}s）]",
                    error_code=ERROR_TIMEOUT,
                )
        else:
            _run_fn()

        if not result_box:
            return ToolResult(
                ok=False, content=f"[工具 {name} 无结果]", error_code=ERROR_TOOL_ERROR
            )
        result = result_box[0]

        # 截断（§3.9：截断附 truncated=true，不存文件）
        if eff_max_chars and eff_max_chars > 0 and len(result.content) > eff_max_chars:
            truncated_content = (
                result.content[:eff_max_chars] + f"…[+{len(result.content) - eff_max_chars}]"
            )
            return ToolResult(
                ok=result.ok,
                content=truncated_content,
                error_code=result.error_code,
                truncated=True,
            )
        return result

    @staticmethod
    def _stringify(result: Any) -> str:
        """把任意结果转成文本（dict/list 序列化为 JSON）。"""
        if isinstance(result, str):
            return result
        return json.dumps(result, ensure_ascii=False)


def _record_failure(registry: ToolRegistry, provider: str, error: str | Exception) -> None:
    """记录一个探询失败：状态进 registry 持久清单，日志留时间线。"""
    message = str(error)
    registry.declaration_failures.append((provider, message))
    logger.warning(f"工具声明探询失败：{provider} -> {message}")


def register_declared_tools(registry: ToolRegistry) -> None:
    """探询各模块的 `<模块名>.ai_tools` 声明并收编进 registry。

    behavior 只认契约不认识模块：按 `services()` 的 `.ai_tools` 后缀搜索。
    应在组装根 import 完全部所有者模块之后调用（时序由 serve.assemble 保证），
    提供方声明必须廉价（只构造 ToolSpec，不联网 / 不建长连接）。

    失败宽容降级：单提供方失败不连坐不炸启动，逐条记 warning 并写入
    `registry.declaration_failures`（供 WebUI / CLI 展示）。
    """
    from aris.service.behavior.tools import knowledge as knowledge_contract
    from aris.service.behavior.tools import mcp as mcp_contract
    from aris.service.behavior.tools import memory as memory_contract
    from aris.service.behavior.tools import platforms as platforms_contract

    declarations = (
        ("behavior.tools.knowledge.ai_tools", knowledge_contract.ai_tools),
        ("behavior.tools.mcp.ai_tools", mcp_contract.ai_tools),
        ("behavior.tools.memory.ai_tools", memory_contract.ai_tools),
        ("behavior.tools.platforms.ai_tools", platforms_contract.ai_tools),
    )
    registry.declaration_failures = []
    for name, contract in declarations:
        if not contract.bound:
            continue
        try:
            specs = contract()
        except Exception as exc:  # noqa: BLE001 —— 单提供方失败不连坐
            _record_failure(registry, name, exc)
            continue
        if specs is None:
            _record_failure(registry, name, "服务返回 None（无声明）")
            continue
        if isinstance(specs, ToolSpec):
            specs = [specs]
        if not isinstance(specs, (list, tuple)):
            _record_failure(registry, name, f"返回类型不是 ToolSpec 列表：{type(specs).__name__}")
            continue
        for spec in specs:
            try:
                registry.register_spec(spec)
            except ValueError as exc:
                _record_failure(registry, name, f"畸形声明：{exc}（{spec!r}）")


__all__ = [
    "DECLARATION_SUFFIX",
    "RegisteredTool",
    "ToolRegistry",
    "register_declared_tools",
]
