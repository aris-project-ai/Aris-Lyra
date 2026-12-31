"""xllamacpp 后端（决策模型，S5 T10 / `plan` §4.12）。

**为什么是它而不是 llama-cpp-python**（T10 spike 结论，2026-12-02 实测）：

- `llama-cpp-python` 0.3.38：包内 grep 无 `systemone` / `decision`，`dir(Llama)` 也没有对应
  方法 → **不提供 decision 入口**，不能作为绑定层；
- `xllamacpp` 0.2.7：README 的 Decision Models 一节给出 `server.handle_systemone(request)`，
  且要求「decision-model GGUF + 含 b11361 及以上的构建」，与 `plan` §4.12 的口径一致。

跑在 **worker venv** 里；本文件**不 import aris**、不 import loguru。

协议口径：`/v1/systemone` 的 `state + questions → answers`；输出是**概率 / 分数，不生成文本**。
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any


class DecisionError(RuntimeError):
    """决策失败：`code` 落在 `decision.*` / `model.*`。"""

    code = "decision.error"

    def __init__(self, message: str, *, code: str | None = None, retryable: bool = False) -> None:
        if code is not None:
            self.code = code
        self.retryable = retryable
        super().__init__(message)


def create() -> DecisionModel:
    """工厂函数（worker 按名字调用）。"""
    return DecisionModel()


class DecisionModel:
    """xllamacpp 的决策封装：加载 / 卸载 / 判定。"""

    def __init__(self) -> None:
        self._server: Any = None
        self._lock = threading.Lock()
        self._model_path = ""

    def load(self, model_path: str, **params: Any) -> None:
        """加载 decision GGUF（普通 chat GGUF 会被 llama.cpp 自己拒绝）。"""
        target = self._resolve_model_file(model_path)
        try:
            import xllamacpp as xlc
        except ImportError as exc:
            raise DecisionError(f"worker 里没有 xllamacpp：{exc}", code="runtime.broken") from exc

        common = xlc.CommonParams()
        common.model.path = str(target)
        n_ctx = int(params.get("n_ctx", 0) or 0)
        if n_ctx > 0:
            common.n_ctx = n_ctx
        threads = int(params.get("threads", 0) or 0)
        if threads > 0:
            common.n_threads = threads
        try:
            self._server = xlc.Server(common)
        except Exception as exc:
            raise DecisionError(
                f"加载 decision GGUF 失败：{exc}", code="model.load_failed"
            ) from exc
        self._model_path = str(target)

    def _resolve_model_file(self, model_path: str) -> Path:
        """把「artifact 目录或文件」归一成一个 GGUF 文件路径。"""
        root = Path(model_path)
        if root.is_file():
            return root
        if not root.is_dir():
            raise DecisionError(f"模型路径不存在：{root}", code="model.not_found")
        candidates = sorted(root.rglob("*.gguf"))
        if not candidates:
            raise DecisionError(f"{root} 下没有 .gguf 文件", code="model.not_found")
        return candidates[0]

    def unload(self) -> None:
        """释放模型（幂等）。"""
        with self._lock:
            self._server = None

    def capabilities(self) -> dict[str, Any]:
        """能力表：决策模型只做判定，不生成文本、不调工具、不流式。"""
        return {
            "chat": False,
            "embedding": False,
            "decision": self._server is not None,
            "tools": False,
            "stream": False,
            "vision": False,
        }

    def decide(self, state: Any, questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """`state + questions → answers`（概率 / 分数，不生成文本）。

        入参是**列表**（协议层按顺序给），`/v1/systemone` 要的是**按 id 的映射**，
        这里做转换并把结果按原顺序还原成列表。
        """
        server = self._server
        if server is None:
            raise DecisionError("模型未加载：先发 load", code="model.not_loaded")
        if not questions:
            return []

        request_questions: dict[str, Any] = {}
        order: list[str] = []
        for index, question in enumerate(questions):
            name = str(question.get("name") or question.get("id") or f"q{index}")
            order.append(name)
            request_questions[name] = {
                "type": _normalise_type(str(question.get("type", "noul"))),
                "instructions": str(question.get("instructions", "")),
                **({"criteria": question["criteria"]} if question.get("criteria") else {}),
            }

        with self._lock:
            try:
                response = server.handle_systemone({"state": state, "questions": request_questions})
            except Exception as exc:
                raise DecisionError(f"判定失败：{exc}", code="device.oom", retryable=True) from exc

        raw = dict((response or {}).get("answers") or {})
        answers: list[dict[str, Any]] = []
        for name in order:
            item = dict(raw.get(name) or {})
            answers.append(
                {
                    "name": name,
                    # 归一化：value 是「选了什么」，probabilities / confidence 是把握
                    "value": item.get("choice")
                    if item.get("choice") is not None
                    else item.get("noul"),
                    "score": item.get("score"),
                    "probabilities": item.get("probabilities"),
                    "confidence": item.get("confidence"),
                    "type": item.get("type"),
                }
            )
        return answers


def _normalise_type(kind: str) -> str:
    """Aris 内部类型 → `/v1/systemone` 的类型。

    `plan` §4.12：`bool → predicate / noul`、`Enum → choice`、`IntEnum → score`；
    其余直接拒绝，不发给模型（免得得到无意义答案）。
    """
    mapping = {
        "bool": "noul",
        "boolean": "noul",
        "predicate": "noul",
        "noul": "noul",
        "choice": "choice",
        "enum": "choice",
        "score": "score",
        "intenum": "score",
    }
    normalised = mapping.get(kind.strip().lower())
    if normalised is None:
        raise DecisionError(
            f"不支持的问题类型：{kind!r}（bool / choice / score 三类之外不发请求）",
            code="decision.invalid_question",
        )
    return normalised


__all__ = ["DecisionError", "DecisionModel", "create"]
