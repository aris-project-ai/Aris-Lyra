"""agent loop：LLM 与工具之间的执行循环。

流程（每轮）：
1. 用当前消息列表 + 工具定义发请求，流式收文本（作为事件透传）。
2. 流结束看完成事件（finish_reason）：
   - 非 tool_calls：本轮是最终回答，结束。
   - tool_calls：把工具调用与结果作为 tool 消息回填，进入下一轮。
最多 max_rounds 轮防死循环。

中间轮（tool_calls + tool 结果）只在循环内存在，不修改传入的消息列表——
持久历史（ChatSession.history）只收最终回答，工具细节不污染。

工具执行（§3.9，S7 落地）：
- 默认串行；并行实验性（tool_call_concurrency ≥2）；concurrency_safe 重叠；
- read_only=False 关卡：写之前等全部结束、写之间串行；
- 结果恒按发出顺序回填；每个 tool_call 补一条 tool 消息（含未执行的）；
- 出错不抛给模型，不整轮失败（ToolResult 宽容降级）；
- eager：chat.toml eager（wait/native/auto/manual，默认 native）；
  openai_chat 无 per-call done 信号 → native 下不提前（退回 wait）。

M1 上收后本类是**进程共享**的：引擎与工具注册表经注入拿到，直接调用；
模型 id 按调用传，不存实例状态。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from enum import StrEnum

from loguru import logger

from aris.core.connection.llm.engine import LLMEngine
from aris.core.connection.llm.message import (
    ChatRequest,
    FinishReason,
    Message,
    MessageRole,
    ToolCall,
)
from aris.core.tools import (
    ERROR_SIBLING_NOT_EXECUTED,
    ToolContext,
    ToolResult,
)
from aris.infra.toml import load_config

from .conf import LoopConfig
from .registry import ToolRegistry

# 流式文本增量事件回调
OnDelta = Callable[[str], None]
# 工具执行事件回调（name + 结果文本）
OnTool = Callable[[str, str], None]
# 中断判断回调
ShouldStop = Callable[[], bool]


class LoopEventType(StrEnum):
    """agent loop 产出事件类型。"""

    DELTA = "delta"
    TOOL = "tool"
    DONE = "done"
    STALL = "stall"
    INTERRUPTED = "interrupted"


_loop_config = load_config(LoopConfig(), "chat.toml")


@dataclass
class LoopEvent:
    """agent loop 的产出事件，供上层（session）驱动流式。"""

    type: str
    content: str = ""
    name: str = ""
    result: str = ""
    model_id: str = ""
    degraded: bool = False
    reasoning_content: str | None = ""
    reasoning_blocks: dict | list | None = None
    # 本轮最后一次请求的 token 用量（提供方在流末尾给出；上下文大小第一手）
    usage: dict[str, int] | None = None


class AgentLoop:
    """工具循环执行器：一次 run 跑完「LLM ↔ 工具」的完整循环。"""

    def __init__(
        self,
        engine: LLMEngine,
        *,
        registry: ToolRegistry,
        max_rounds: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
    ) -> None:
        self.engine = engine
        self.registry = registry
        self.max_rounds = _loop_config.max_rounds if max_rounds is None else max_rounds
        self.temperature = temperature
        self.top_p = top_p

    def iter_events(
        self,
        messages: list[Message],
        *,
        model_id: str,
        thinking: str | None = None,  # 档位字符串原样透传；None=不传（§4.3.1）
        should_stop: ShouldStop | None = None,
        tools_enabled: bool = True,
        tool_context: ToolContext | None = None,
        error_text: str | None = None,
        maintenance: bool = False,
        max_rounds: int | None = None,
    ) -> Iterator[LoopEvent]:
        """迭代执行循环，产出事件流。

        tool_context：本轮工具上下文（cid / turn_id / trigger / allowed_tools）；调用方给出，
        loop 补全 conversation 后交给 registry，工具按需读取（不进 LLM）。
        error_text：角色级报错文案（§4.27⑬ custom 态），透传给 engine。
        maintenance：维护调用标记（事件抽取 / compact / 两周记）。跳过「请求前 compact 检查」、
        不计轮次统计、不触发新回合与 autorun（MEMORY §8）。当前 compact 检查与轮次统计
        尚未存在，标记先只透传记录，T10 起生效。
        max_rounds：本次调用的轮数上限（覆盖实例默认）；维护调用用它收紧循环。
        """
        if maintenance:
            logger.debug("维护调用：跳过 compact 检查与轮次统计")
        work = list(messages)
        tools = self.registry.definitions(tool_context) if tools_enabled else []
        last_usage: dict[str, int] | None = None
        rounds = self.max_rounds if max_rounds is None else max_rounds
        for _ in range(rounds):
            base_request = ChatRequest(
                model_id=model_id,
                messages=work,
                tools=tools,
                thinking=thinking,
                temperature=self.temperature,
                top_p=self.top_p,
            )
            deltas = self.engine.stream_deltas(base_request, error_text=error_text)
            content = ""
            reasoning = ""
            tool_calls: list[ToolCall] = []
            finish_reason: str | None = None
            used_model: str | None = None
            degraded = False
            for delta in deltas:
                usage = getattr(delta, "usage", None)
                if usage:
                    last_usage = usage
                if should_stop is not None and should_stop():
                    yield LoopEvent(type=LoopEventType.INTERRUPTED)
                    return
                if delta.stall:
                    yield LoopEvent(type=LoopEventType.STALL, content=delta.content)
                    continue
                if delta.content:
                    content += delta.content
                    yield LoopEvent(type=LoopEventType.DELTA, content=delta.content)
                if delta.reasoning:
                    reasoning += delta.reasoning
                if delta.finish_reason:
                    finish_reason = delta.finish_reason
                    tool_calls = delta.tool_calls or []
                    used_model = delta.model_id
                    degraded = delta.degraded

            if finish_reason != FinishReason.TOOL_CALLS:
                yield LoopEvent(
                    type=LoopEventType.DONE,
                    content=content,
                    model_id=used_model or model_id,
                    degraded=degraded,
                    reasoning_content=reasoning or None,
                    usage=last_usage,
                )
                return

            # 执行工具并回填（§3.9 语义）
            work.append(
                Message(
                    role=MessageRole.ASSISTANT,
                    content=content or None,
                    reasoning_content=reasoning or None,
                    tool_calls=tool_calls,
                )
            )
            conversation = "\n".join(m.content or "" for m in work if m.role != MessageRole.SYSTEM)[
                -20000:
            ]
            ctx = replace(tool_context or ToolContext(), conversation=conversation)
            pairs = self._execute_tools(tool_calls, context=ctx)
            for tc, result in pairs:
                result_text = result.content
                yield LoopEvent(type=LoopEventType.TOOL, name=tc.name, result=result_text)
                work.append(Message(role=MessageRole.TOOL, content=result_text, tool_call_id=tc.id))

        yield LoopEvent(
            type=LoopEventType.DONE,
            content=content,
            model_id=used_model or model_id,
            degraded=degraded,
            reasoning_content=reasoning or None,
            usage=last_usage,
        )

    # ------------------------------------------------------------------ 工具执行（§3.9）

    def _execute_tools(
        self,
        tool_calls: list[ToolCall],
        *,
        context: ToolContext,
    ) -> list[tuple[ToolCall, ToolResult]]:
        """执行一批工具调用，返回 [(tool_call, ToolResult)] 按发出顺序。

        串行（默认）直接逐条执行；
        并行实验性（tool_call_concurrency ≥2 或 0）按 §3.9 语义调度：
        concurrency_safe 可重叠、read_only=False 关卡、结果按序回填。
        """
        concurrency = _loop_config.tool_call_concurrency
        if concurrency == 1 or len(tool_calls) <= 1:
            return [self._execute_one(tc, context) for tc in tool_calls]
        return self._execute_parallel(tool_calls, context=context, max_concurrent=concurrency)

    def _execute_one(
        self,
        tc: ToolCall,
        context: ToolContext,
    ) -> tuple[ToolCall, ToolResult]:
        """执行单个工具调用。"""
        result = self.registry.execute(
            tc.name,
            tc.arguments,
            context=context,
            tool_timeout_s=_loop_config.tool_timeout_s,
            tool_result_max_chars=_loop_config.tool_result_max_chars,
        )
        return (tc, result)

    def _execute_parallel(
        self,
        tool_calls: list[ToolCall],
        *,
        context: ToolContext,
        max_concurrent: int,
    ) -> list[tuple[ToolCall, ToolResult]]:
        """并行执行（实验性）：concurrency_safe 重叠，写关卡，结果按序回填。

        调度规则（§3.9）：
        - concurrency_safe=True 的连续工具可并行（受 max_concurrent 上限）；
        - read_only=False（写）= 关卡：等前面全部结束才自己独占执行；
        - concurrency_safe=False 的读工具也串行（不并行，保守默认）；
        - 结果恒按发出顺序回填。
        """
        n = len(tool_calls)
        results: list[ToolResult | None] = [None] * n
        infos = [self.registry.get_info(tc.name) for tc in tool_calls]

        with ThreadPoolExecutor(max_workers=max(max_concurrent, 1)) as pool:
            futures: dict[int, Future] = {}
            for i in range(n):
                info = infos[i]
                is_safe = info is not None and info.concurrency_safe
                is_write = info is not None and not info.read_only

                if is_write and futures:
                    # 写关卡：等前面全部结束再执行写操作
                    for f in futures.values():
                        f.result()
                    futures.clear()

                if is_safe and not is_write:
                    # 可并行：提交到线程池
                    futures[i] = pool.submit(self._execute_one, tool_calls[i], context)
                else:
                    # 不可并行：先等前面提交的完成，再串行执行
                    for f in futures.values():
                        f.result()
                    futures.clear()
                    results[i] = self._execute_one(tool_calls[i], context)[1]

            # 等剩余的并行任务
            for f in futures.values():
                f.result()

        # 回填（未执行的补 sibling_not_executed）
        final: list[tuple[ToolCall, ToolResult]] = []
        for i, tc in enumerate(tool_calls):
            r = results[i]
            if r is None:
                r = ToolResult(ok=False, content="", error_code=ERROR_SIBLING_NOT_EXECUTED)
            final.append((tc, r))
        return final
