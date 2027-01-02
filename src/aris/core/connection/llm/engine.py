"""LLM 调用编排：单链 fallback + 首字占位 + 空输出重试（§4.2 / S7 §5）。

时序（S7 §5）：
1. 起点 = 请求携带的模型引用（会话显式切换；否则 default_model）；
2. 可重试错误（429 / 5xx / 网络 / 超时）→ 同模型同 provider 重试一次；
3. 仍失败 / 不可重试（鉴权 / 配额 / 请求非法）→ 顶层 fallback_models 逐条尝试；
4. 链走完仍失败 → 停在占位，等下一次请求。

硬规则：
- 已吐真实内容或已执行工具后不切换（避免重复文本与重复工具副作用）；
- 空输出重试：只回 reasoning 无 content 时同模型重试 1 次，不计入 fallback；
- 不粘滞：fallback 成功不改下一次请求起点；不竞速（llm.race / 模型级 fallback 已删）；
- 占位从第一次请求计时，fallback 不重置；占位每请求只发一次；
- SDK 内建重试关闭（max_retries=0），重试只由 engine 负责；
- 本地条目（origin=local）：加载 + 推理计入总预算；busy / 加载失败 / 预算不足跳下一条。
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Iterator
from dataclasses import replace

from loguru import logger

from ....service.inference import chat as inference_chat
from .adapters.base import StreamDelta
from .config import LLMModel, LLMProvider, ProviderConfig, ProviderConfigError
from .errors import ContextOverflowError, LLMError, is_retryable
from .message import ChatRequest
from .thinking import resolve_thinking_level
from .transport import stream_chat


class _StreamEnd:
    """后台流结束哨兵（单例比较用）。"""


_STREAM_END = _StreamEnd()


class _StreamRunner:
    """后台线程消费流式增量，主生成器按需（可带超时）取出。

    取消置停止位：线程在下一个增量处停下（daemon，不阻塞退出）。
    """

    def __init__(
        self,
        provider: LLMProvider,
        request: ChatRequest,
        timeout: float,
    ) -> None:
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(provider, request, timeout), daemon=True
        )
        self._thread.start()

    def _run(self, provider: LLMProvider, request: ChatRequest, timeout: float) -> None:
        stream = stream_chat(provider, request, timeout=timeout)
        try:
            for delta in stream:
                if self._stop.is_set():
                    break
                self._q.put(delta)
            self._q.put(_STREAM_END)
        except Exception as e:  # noqa: BLE001 —— 统一经队列上抛给主线程
            if not self._stop.is_set():
                self._q.put(e)
        finally:
            self._stop.set()
            close = getattr(stream, "close", None)  # 取消 / 提前放弃时立即关闭底层 HTTP 流
            if callable(close):
                close()

    def get(self, timeout: float | None = None) -> object:
        """取一个增量；空队列超时抛 queue.Empty。"""
        return self._q.get(timeout=timeout)

    def cancel(self) -> None:
        """置停止位。"""
        self._stop.set()


class LLMEngine:
    """LLM 统一出入口：单链 fallback + 首字占位 + 错误处理（§4.2 定稿口径）。"""

    def __init__(
        self,
        providers: ProviderConfig,
        *,
        timeout: float,
        first_token_stall: float,
        error_mode: str = "custom",
        error_text: str = "help",
    ):
        self.providers = providers
        self.timeout = timeout  # 总体超时预算（秒）
        self.first_token_stall = first_token_stall  # 首字占位阈值（秒）
        self.error_mode = error_mode  # 四态：off / raw / auto / custom（§4.27⑬）
        self.error_text = error_text  # custom 的全局文案（角色级由调用方传入覆盖）
        # 注册为统一服务（实例自注册，重名覆盖会记警告）

    # ------------------------------------------------------------------ 服务入口

    def stream(self, request: ChatRequest, *, error_text: str | None = None) -> Iterator[str]:
        """纯文本流式：过滤掉完成事件与首字占位，只产出真实文本增量。

        error_text：角色级报错文案（custom 态优先于全局）；None = 用全局。
        """
        for d in self.stream_deltas(request, error_text=error_text):
            if d.content and not d.stall:
                yield d.content

    def stream_deltas(
        self, request: ChatRequest, *, error_text: str | None = None
    ) -> Iterator[StreamDelta]:
        """完整流式增量（含流结束的完成事件与首字占位）。

        error_text：角色级报错文案（custom 态优先于全局）；None = 用全局。
        """
        yield from self._stream_deltas(request, role_error_text=error_text)

    # ------------------------------------------------------------------ 单链 fallback

    def _stream_deltas(
        self, request: ChatRequest, *, role_error_text: str | None = None
    ) -> Iterator[StreamDelta]:
        """单链执行：起点 → 重试一次 → fallback 链 → 占位。"""
        stall_text = self._stall_text(role_error_text)
        chain = [request.model_id, *self.providers.fallback_models]
        # 去重保序：起点若也在链里不重复跑
        seen: set[str] = set()
        entries: list[str] = []
        for ref in chain:
            if ref not in seen:
                seen.add(ref)
                entries.append(ref)

        start = time.monotonic()
        stall_deadline = start + self.first_token_stall
        stall_state = {"emitted": False, "produced": False}
        first_error: LLMError | None = None

        for ref in entries:
            remaining = self.timeout - (time.monotonic() - start)
            if remaining <= 0:
                logger.warning("总体超时预算已耗尽，停止 fallback 链")
                break
            try:
                provider, model = self.providers.resolve(ref)
            except ProviderConfigError as exc:
                logger.warning(f"fallback 项 {ref!r} 解析失败：{exc}")
                continue

            is_start = ref == request.model_id
            attempts = 2 if provider.origin != "local" else 1  # 可重试错误重试一次
            for attempt in range(1, attempts + 1):
                if attempt > 1:
                    remaining = self.timeout - (time.monotonic() - start)
                    if remaining <= 0:
                        break
                    logger.info(f"provider {provider.id} 可重试错误，重试一次")
                attempt_timeout = min(provider.timeout, self.timeout - (time.monotonic() - start))
                if attempt_timeout <= 0:
                    break

                effective = replace(self._effective_request(request, model, ref), model_id=ref)
                emitted = False
                ran_tools = False
                runner = self._start_entry(provider, effective, attempt_timeout)
                try:
                    for delta in self._consume_attempt(
                        runner, stall_deadline, stall_state, stall_text
                    ):
                        produced = bool(
                            (delta.content and not delta.stall)
                            or delta.reasoning
                            or delta.finish_reason
                        )
                        if produced:
                            emitted = True
                        if delta.finish_reason:
                            delta = replace(delta, model_id=ref, degraded=not is_start)
                        yield delta
                    return  # 成功，结束
                except LLMError as e:
                    e.provider_id = provider.id
                    if isinstance(e, ContextOverflowError):
                        # 请求本身太大:切换下家通常也没用,交给上层压缩后重试。
                        # 不发占位 / 报错文案,也不广播提醒(不是提供方故障)。
                        logger.warning(f"provider {provider.id} 拒绝超长请求，交给上层压缩：{e}")
                        raise
                    logger.error(f"provider {provider.id} 失败: {e}")
                    if emitted or ran_tools:
                        # 已吐真实内容 / 已执行工具：不切换，直接错误处理
                        logger.error("中途失败且已产出，进入错误处理（不切换）")
                        yield from self._handle_failure(
                            e,
                            stall_emitted=stall_state["emitted"],
                            role_error_text=role_error_text,
                        )
                        return
                    if not is_retryable(e) or attempt >= attempts:
                        if is_start and first_error is None:
                            first_error = e
                        break  # 本条耗尽 / 不可重试 → 下一条
                    continue  # 可重试错误：同模型同 provider 再试一次
                finally:
                    runner.cancel()

        logger.error("fallback 链走完仍失败，进入错误处理")
        error = first_error or LLMError("所有提供方均失败")
        if isinstance(error, ContextOverflowError):
            raise error
        yield from self._handle_failure(
            error,
            stall_emitted=stall_state["emitted"],
            role_error_text=role_error_text,
        )

    # ------------------------------------------------------------------ 条目执行

    def _start_entry(
        self, provider: LLMProvider, request: ChatRequest, timeout: float
    ) -> _StreamRunner | _LocalRunner:
        """按条目类型起流：云端走协议适配；本地走 inference（加载+推理计入预算）。"""
        if provider.origin == "local":
            return _LocalRunner(provider, request, timeout)
        return _StreamRunner(provider, request, timeout)

    def _effective_request(
        self, request: ChatRequest, model: LLMModel | None, ref: str
    ) -> ChatRequest:
        """按「请求级 > 模型级 > 提供方默认」解析思考档位（§4.3.1，非思考模型忽略）。"""
        level = resolve_thinking_level(request.thinking, model)
        if level == request.thinking:
            return request
        return replace(request, thinking=level)

    def _stall_text(self, role_error_text: str | None) -> str:
        """首字占位文案：off 不出现；其余态沿用 custom 文字（此时还没有具体报错）。"""
        if (self.error_mode or "").strip().lower() == "off":
            return ""
        from .error_text import format_llm_error

        return format_llm_error(
            "custom", None, global_text=self.error_text, role_text=role_error_text
        )

    def _consume_attempt(
        self,
        runner: _StreamRunner | _LocalRunner,
        stall_deadline: float,
        stall_state: dict,
        stall_text: str,
    ) -> Iterator[StreamDelta]:
        """串行消费一个后台流：到占位时点仍无产出先吐占位，其余增量透传。

        占位只为「首字过慢」：一旦本请求产出过真实内容，后续变慢不再发第二遍。
        流正常结束返回；流错误以原类型上抛（供上层重试/切换判定）。
        """
        while True:
            wait: float | None
            if not stall_state["emitted"] and not stall_state["produced"]:
                wait = stall_deadline - time.monotonic()
                if wait <= 0:
                    stall_state["emitted"] = True
                    if stall_text:
                        yield StreamDelta(stall=True, content=stall_text)
                    wait = None
            else:
                wait = None
            try:
                item = runner.get(timeout=wait)
            except queue.Empty:
                continue
            if item is _STREAM_END:
                return
            if isinstance(item, Exception):
                raise item
            assert isinstance(item, StreamDelta)
            if (item.content and not item.stall) or item.reasoning or item.finish_reason:
                stall_state["produced"] = True
            yield item

    def _handle_failure(
        self,
        error: Exception,
        *,
        stall_emitted: bool = False,
        role_error_text: str | None = None,
    ) -> Iterator[StreamDelta]:
        """错误处理：记录日志、广播提醒、按四态产出报错文案（一轮最多一条）。

        role_error_text：角色级 character.toml 的 error_text（custom 态优先于全局）；
        由调用方（turn 层）解析后传入 —— engine 不认识 cid、不调总线。
        """
        logger.error(f"LLM 调用失败（{error.__class__.__name__}）: {error}")
        from .notify import broadcast

        broadcast(
            "Aris LLM 连接异常",
            f"所有提供方均失败：{error}",
        )
        if stall_emitted:
            return  # 已发过首字占位，本轮不再补报错文案
        from .error_text import format_llm_error

        text = format_llm_error(
            self.error_mode,
            error,
            global_text=self.error_text,
            role_text=role_error_text,
        )
        if text:
            yield StreamDelta(content=text)


class _LocalRunner:
    """本地条目的后台执行器：经 inference.chat 拉流（加载+推理计入预算）。

    busy / 加载失败 / 预算不足 → 立即以 LLMError（不可重试）结束，由引擎跳下一条。
    """

    def __init__(self, provider: LLMProvider, request: ChatRequest, timeout: float) -> None:
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(provider, request, timeout), daemon=True
        )
        self._thread.start()

    def _run(self, provider: LLMProvider, request: ChatRequest, timeout: float) -> None:
        try:
            deadline = time.monotonic() + timeout
            model_id = request.model_id.split("/", 1)[1]
            for delta in inference_chat(
                model_id,
                [
                    {
                        "role": m.role,
                        "content": m.content,
                        "tool_calls": [
                            {"id": t.id, "name": t.name, "arguments": t.arguments}
                            for t in (m.tool_calls or [])
                        ],
                    }
                    for m in request.messages
                ],
                thinking=request.thinking,
                budget_s=timeout,
            ):
                if self._stop.is_set():
                    break
                if time.monotonic() > deadline:
                    self._q.put(LLMError("本地推理超出总预算"))
                    break
                self._q.put(delta)
            self._q.put(_STREAM_END)
        except Exception as e:  # noqa: BLE001 —— 统一经队列上抛
            if not self._stop.is_set():
                self._q.put(LLMError(str(e)))
        finally:
            self._stop.set()

    def get(self, timeout: float | None = None) -> object:
        return self._q.get(timeout=timeout)

    def cancel(self) -> None:
        self._stop.set()
