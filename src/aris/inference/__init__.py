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

from .conf import InferenceConfig, get_inference_config

# 本模块声明的总线服务：serve 的 services 步骤据此统一核验（AGENTS §6）
REQUIRED_SERVICES: tuple[str, ...] = ()


def register() -> None:
    """注册 inference 的总线服务（由组装根按模块开关显式调用）。"""
    from ..core import provide

    provide("inference.status", _status)


def _status() -> dict[str, object]:
    """总线服务 `inference.status`：只读事实（不下载、不安装、不加载模型）。"""
    from .service import status

    return status()


__all__ = [
    "REQUIRED_SERVICES",
    "InferenceConfig",
    "get_inference_config",
    "register",
]
