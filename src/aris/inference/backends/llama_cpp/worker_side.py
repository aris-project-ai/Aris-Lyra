"""llama.cpp chat 后端（S5 §4 / T5）。

跑在 **worker venv** 里（Python 3.13 + llama-cpp-python）：主进程不装它，也装不了
（PyPI 只有 sdist，源码编译要完整 CMake）。本文件**不 import aris**、不 import loguru。

设计要点：

- **GGUF 里的 chat template 交给 llama.cpp 渲染**（C++），Python 侧不跑 Jinja（S5 §12）；
- **工具能力按 chat template 探测**，不按文件名猜（S5 §4「能力来源」）；
- 取消靠外部 Event：生成在后台线程里跑，主循环还能收 `chat.cancel`。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any


class ChatError(RuntimeError):
    """worker 侧 chat 失败：`code` 落在 `model.*` / `device.*`。"""

    code = "model.error"

    def __init__(self, message: str, *, code: str | None = None, retryable: bool = False) -> None:
        if code is not None:
            self.code = code
        self.retryable = retryable
        super().__init__(message)


def create() -> LlamaChat:
    """工厂函数（worker 按名字调用）。"""
    return LlamaChat()


class LlamaChat:
    """llama.cpp 的对话封装：加载 / 卸载 / 流式生成 / 能力上报。"""

    def __init__(self) -> None:
        self._llm: Any = None
        self._model_path = ""
        self._n_ctx = 0
        self._n_ctx_train = 0
        self._chat_format = ""
        self._supports_tools = False
        self._params: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def load(self, model_path: str, **params: Any) -> None:
        """加载 GGUF。`model_path` 可以是文件，也可以是只含 .gguf 的目录。"""
        target = self._resolve_model_file(model_path)
        self._params = dict(params)
        try:
            from llama_cpp import Llama
        except ImportError as exc:
            raise ChatError(
                f"worker 里没有 llama-cpp-python：{exc}", code="runtime.broken"
            ) from exc

        kwargs: dict[str, Any] = {"model_path": str(target), "verbose": False}
        n_ctx = int(params.get("n_ctx", 0) or 0)
        if n_ctx > 0:
            kwargs["n_ctx"] = n_ctx
        threads = int(params.get("threads", 0) or 0)
        if threads > 0:
            kwargs["n_threads"] = threads
        gpu_layers = int(params.get("n_gpu_layers", 0) or 0)
        if gpu_layers:
            kwargs["n_gpu_layers"] = gpu_layers
        chat_format = str(params.get("chat_format", "") or "").strip()
        if chat_format:
            kwargs["chat_format"] = chat_format

        try:
            self._llm = Llama(**kwargs)
        except Exception as exc:
            raise ChatError(f"加载 GGUF 失败：{exc}", code="model.load_failed") from exc

        self._model_path = str(target)
        self._probe_capabilities()

    def _resolve_model_file(self, model_path: str) -> Path:
        """把「artifact 目录或文件」归一成一个 GGUF 文件路径。"""
        root = Path(model_path)
        if root.is_file():
            return root
        if not root.is_dir():
            raise ChatError(f"模型路径不存在：{root}", code="model.not_found")
        candidates = sorted(root.rglob("*.gguf"))
        if not candidates:
            raise ChatError(f"{root} 下没有 .gguf 文件", code="model.not_found")
        return candidates[0]

    def _probe_capabilities(self) -> None:
        """加载后探测实际值（S5 §4「加载后探测校正」）。"""
        llm = self._llm
        ctx = getattr(llm, "n_ctx", None)
        self._n_ctx = int(ctx() if callable(ctx) else (ctx or 0))
        trained = getattr(llm, "n_ctx_train", None)
        self._n_ctx_train = int(trained() if callable(trained) else (trained or 0))

        metadata = getattr(llm, "metadata", None) or {}
        template = str(metadata.get("tokenizer.chat_template", "") or "")
        # 工具能力看模板：出现工具相关的 Jinja 分支才算支持，不按文件名猜
        self._supports_tools = any(
            marker in template for marker in ("tools", "tool_call", "function")
        )
        self._chat_format = str(getattr(llm, "chat_format", "") or "")

    def unload(self) -> None:
        """释放模型（幂等）。"""
        self._llm = None
        self._n_ctx = 0
        self._n_ctx_train = 0
        self._supports_tools = False

    def capabilities(self) -> dict[str, Any]:
        """能力表（真值来自加载后的探测）。"""
        return {
            "chat": self._llm is not None,
            "embedding": False,
            "decision": False,
            "tools": self._supports_tools,
            "stream": True,
            "vision": False,
            "n_ctx": self._n_ctx,
            "n_ctx_train": self._n_ctx_train,
            "chat_format": self._chat_format,
        }

    # ------------------------------------------------------------------
    # 生成
    # ------------------------------------------------------------------

    def chat(
        self,
        messages: list[dict[str, Any]],
        params: dict[str, Any] | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> Iterator[dict[str, Any]]:
        """流式生成：逐条产出 `{"kind": ..., "text": ...}`。

        `kind`：`content`（正文）/ `tool_call`（工具调用 JSON）/ `finish`（结束原因）。
        取消时立即停止并产出 `finish: cancelled`（S5 §5「取消」）。
        """
        llm = self._llm
        if llm is None:
            raise ChatError("模型未加载：先发 load", code="model.not_loaded")
        options = dict(params or {})

        request: dict[str, Any] = {
            "messages": messages,
            "stream": True,
            "temperature": float(options.get("temperature", 0.8) or 0.8),
            "top_p": float(options.get("top_p", 0.95) or 0.95),
            "top_k": int(options.get("top_k", 40) or 40),
        }
        max_tokens = options.get("max_tokens")
        if max_tokens:
            request["max_tokens"] = int(max_tokens)
        stop = options.get("stop")
        if stop:
            request["stop"] = stop
        tools = options.get("tools")
        if tools:
            if not self._supports_tools:
                raise ChatError(
                    "这个模型的 chat template 不支持工具调用",
                    code="model.tools_unsupported",
                )
            request["tools"] = tools
            request["tool_choice"] = "auto"

        try:
            stream = llm.create_chat_completion(**request)
        except Exception as exc:
            raise ChatError(f"推理启动失败：{exc}", code="device.oom", retryable=True) from exc

        finish = "stop"
        for chunk in stream:
            if cancel is not None and cancel.is_set():
                finish = "cancelled"
                break
            choices = chunk.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            delta = choice.get("delta") or {}
            text = delta.get("content")
            if text:
                yield {"kind": "content", "text": str(text)}
            for call in delta.get("tool_calls") or []:
                yield {"kind": "tool_call", "text": json.dumps(call, ensure_ascii=False)}
            if choice.get("finish_reason"):
                finish = str(choice["finish_reason"])
        yield {"kind": "finish", "text": finish}


__all__ = ["ChatError", "LlamaChat", "create"]
