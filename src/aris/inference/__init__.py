"""本地推理（inference）——本地模型 / 推理后端 / 运行时的管理模块。

契约见 `docs/process/v1/S5-local-inference.md`；总纲见 `docs/process/v1.0.0-plan.md` §4.29。

定位：**叶子基础设施模块**，只依赖 `infra` / `core`；不碰数据库、不 import 业务模块。
`store` 经总线调 `inference.embed` 取向量，方向恒为单向。

术语三层（AGENTS §4 与本模块文档一致）：

- **本地模型**：用户可见条目（`catalog/`，四层结构 model / artifact / backend / runtime）；
- **推理后端**：llama.cpp / ONNX Runtime / vLLM-Omni（`backends/`）；
- **运行时**：`<data>/runtime/<backend>/<variant>/<version>/venv` 下的隔离 venv（`runtime/`）。

`__init__` 只做定义 / re-export：`provide()` 收进 `register()`（AGENTS §6），
import 本模块不注册服务、不登记迁移、不碰文件系统。
"""

from __future__ import annotations

from typing import Any

from aris.service.inference import chat as bus_inference_chat
from aris.service.inference import hardware as bus_inference_hardware
from aris.service.inference import scheduler as bus_inference_scheduler
from aris.service.inference import status as bus_inference_status
from aris.service.inference.embed import EmbeddingIdentity
from aris.service.inference.embed import dimension as bus_inference_embed_dimension
from aris.service.inference.embed import identity as bus_inference_embed_identity
from aris.service.inference.embed import preload as bus_inference_embed_preload
from aris.service.inference.embed import run as bus_inference_embed_run
from aris.service.inference.embed import status as bus_inference_embed_status
from aris.service.inference.model import load as bus_inference_model_load
from aris.service.inference.model import unload as bus_inference_model_unload
from aris.service.inference.models import add as bus_inference_models_add
from aris.service.inference.models import add_custom as bus_inference_models_add_custom
from aris.service.inference.models import (
    local_chat_models as bus_inference_models_local_chat_models,
)
from aris.service.inference.models import recommended as bus_inference_models_recommended
from aris.service.inference.page import overview as bus_inference_page_overview
from aris.service.inference.runtime import install as bus_inference_runtime_install
from aris.service.inference.runtime import list as bus_inference_runtime_list
from aris.service.inference.runtime import remove as bus_inference_runtime_remove

from .conf import InferenceConfig, get_inference_config

# 本模块声明的总线服务：serve 的 services 步骤据此统一核验（AGENTS §6）
REQUIRED_SERVICES: tuple[object, ...] = ()


def register() -> None:
    """注册 inference 的总线服务（由组装根按模块开关显式调用）。"""

    bus_inference_chat.bind(_chat)
    bus_inference_status.bind(_status)
    bus_inference_hardware.bind(_hardware)
    bus_inference_runtime_list.bind(_runtime_list)
    bus_inference_runtime_install.bind(_runtime_install)
    bus_inference_runtime_remove.bind(_runtime_remove)
    bus_inference_embed_run.bind(_embed)
    bus_inference_embed_dimension.bind(_embed_dimension)
    bus_inference_embed_preload.bind(_embed_preload)
    bus_inference_embed_status.bind(_embed_status)
    bus_inference_embed_identity.bind(_embed_identity)
    bus_inference_models_recommended.bind(_models_recommended)
    bus_inference_models_add.bind(_models_add)
    bus_inference_model_load.bind(_model_load)
    bus_inference_model_unload.bind(_model_unload)
    bus_inference_scheduler.bind(_scheduler_snapshot)
    bus_inference_page_overview.bind(_page_overview)
    bus_inference_models_add_custom.bind(_models_add_custom)
    bus_inference_models_local_chat_models.bind(_local_chat_models)


def _chat(
    model_id: str,
    messages: list[dict[str, Any]],
    *,
    thinking: str | None = None,
    budget_s: float | None = None,
) -> Any:
    """总线服务 inference.chat：本地 chat 流式推理（加载 + 推理计入调度预算）。"""
    from .chat import chat_stream

    return chat_stream(model_id, messages, thinking=thinking, budget_s=budget_s)


def _local_chat_models() -> Any:
    """总线服务 inference.models.local_chat_models：投影本地 chat 模型给 LLM provider。"""
    from aris.core.connection.llm.config import LLMModel

    from .catalog import models as catalog

    return [
        LLMModel(
            id=entry.id,
            name=entry.display_name or entry.id,
            request_name=entry.id,
            model_kind="chat",
        )
        for entry in catalog.list_entries()
        if entry.kind == "chat"
    ]


def _status() -> dict[str, Any]:
    """总线服务 `inference.status`：只读事实（不下载、不安装、不加载模型）。"""
    from .service import status

    return status()


def _hardware() -> dict[str, Any]:
    """总线服务 `inference.hardware`：GPU / 磁盘 / CPU 探测（每次现探，不落盘）。"""
    from .service import hardware

    return hardware()


def _runtime_list() -> list[dict[str, Any]]:
    """总线服务 `inference.runtime.list`：已安装的运行时三层清单。"""
    from .service import runtime_list

    return runtime_list()


def _runtime_install(
    backend: str,
    *,
    variant: str | None = None,
    version: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """总线服务 `inference.runtime.install`：装一个推理后端（幂等、蓝绿切换）。"""
    from .service import runtime_install

    return runtime_install(backend, variant=variant, version=version, force=force)


def _runtime_remove(backend: str, *, variant: str | None = None) -> list[str]:
    """总线服务 `inference.runtime.remove`：卸载后端 × 变体的全部版本。"""
    from .service import runtime_remove

    return runtime_remove(backend, variant=variant)


def _embed(texts: list[str]) -> list[list[float]]:
    """总线服务 `inference.embed`：文本 → 向量（经 worker）。"""
    from .embed import embed

    return embed(texts)


def _embed_dimension() -> int:
    """总线服务 `inference.embed.dimension`：不加载模型地给维度。"""
    from .embed import dimension

    return dimension()


def _embed_preload() -> dict[str, Any]:
    """总线服务 `inference.embed_preload`：后台预热，立即返回。"""
    from .embed import preload

    return preload()


def _embed_status() -> dict[str, Any]:
    """总线服务 `inference.embed_status`：预热状态（不触发加载）。"""
    from .embed import service

    return service().status()


def _models_recommended() -> list[dict[str, Any]]:
    """总线服务 `inference.models.recommended`：推荐清单（含元信息）。"""
    from .catalog import recommended

    return [
        {
            "model_id": item.model_id,
            "display_name": item.display_name,
            "repo": item.repo,
            "license": item.license,
            "kind": item.kind,
            "verified": item.verified,
            "notes": item.notes,
            "dimension": item.dimension,
            "backend": item.backend,
            "meta": item.meta.to_dict() if item.meta is not None else None,
        }
        for item in recommended.RECOMMENDED
    ]


def _models_add(model_id: str) -> dict[str, Any]:
    """总线服务 `inference.models.add`：下载并登记一个推荐模型（元信息自动写全）。"""
    from .service import model_add_recommended

    return model_add_recommended(model_id)


def _models_add_custom(model_id: str, **options: Any) -> dict[str, Any]:
    """总线服务 `inference.models.add_custom`：添加自定义模型（下载或本地导入）。"""
    from .service import model_add_custom

    return model_add_custom(model_id, **options)


def _model_load(
    model_id: str,
    *,
    artifact_id: str | None = None,
    mode: str = "on_demand",
    forced: bool = False,
) -> dict[str, Any]:
    """总线服务 `inference.model.load`：加载本地模型（幂等，预算不足报 device.oom）。"""
    from .service import model_load

    return model_load(model_id, artifact_id=artifact_id, mode=mode, forced=forced)


def _model_unload(model_id: str) -> bool:
    """总线服务 `inference.model.unload`：卸载本地模型。"""
    from .service import model_unload

    return model_unload(model_id)


def _scheduler_snapshot() -> dict[str, Any]:
    """总线服务 `inference.scheduler`：预算 / 已用 / 在内存的模型表。"""
    from .service import scheduler_snapshot

    return scheduler_snapshot()


def _page_overview() -> dict[str, Any]:
    """总线服务 `inference.page.overview`：页面一次性要的全部数据（只读）。

    只给数据模型——**页面布局由开发者设计**（S5 §11 / T9）。
    """
    from .page import overview

    return overview()


def _embed_identity() -> EmbeddingIdentity:
    """总线服务 `inference.embed.identity`：当前 embedding 模型身份（不加载模型）。

    给知识库 / 记忆做「库绑定 vs 当前模型」校验用；`model` 是 artifact id，
    `revision` 取推荐清单里的 revision（自定义模型为空）。
    """
    from .embed import identity

    return identity()


__all__ = [
    "REQUIRED_SERVICES",
    "InferenceConfig",
    "get_inference_config",
    "register",
]
