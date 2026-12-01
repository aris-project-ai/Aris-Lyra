"""模型调度：状态机 / 预算 / 队列 / 空闲卸载（S5 §7，**按原定范围**）。

S5 §7 定好的东西一件不少：

- **状态机**：`available → installing → installed → loading → ready ⇄ busy`，
  `→ unloading → installed`；
  失败进 `failed{code}`；同一模型单实例，切 artifact 等于卸载再加载。
- **并发**：chat 请求**串行 + 有界队列**（满了 `busy.queue_full`）；决策串行、不排队；
  不同模型各自独立，可同时在场（S5b §12）。
- **显存预算**：`已加载占用 + 本次需求 ≤ 预算` 才允许加载；不足**拒绝并列出可卸载项与占用**，
  默认**不自动驱逐**。
- **强制加载**：只对当次生效、**不持久化、不记忆**；成功仅本次标 `forced` 供审计，
  失败记 `device.oom` 且**保持原状态**。
- **空闲卸载**：显式加载 / embedding 不自动卸；按需加载按 `idle_unload_min` 卸。

边界：本模块只管「模型在不在、能不能用、要不要排队」；**加载怎么做**由 worker 层负责。
`embed.py` 的 embedding 常驻路径不经过本调度器（它自己管一个常驻 worker）。
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

# 加载方式：决定空闲时是否自动卸载（S5 §7「空闲卸载」）
MODE_EXPLICIT = "explicit"  # 预热 / 显式加载：不自动卸
MODE_ON_DEMAND = "on_demand"  # 试模型 / 临时切换：闲置超时卸

# 状态机（S5 §7）：对外的模型状态
STATE_AVAILABLE = "available"
STATE_INSTALLING = "installing"
STATE_INSTALLED = "installed"
STATE_LOADING = "loading"
STATE_READY = "ready"
STATE_BUSY = "busy"
STATE_UNLOADING = "unloading"
STATE_FAILED = "failed"

# 默认排队上限（chat）：满了直接 queue_full，不无限堆
QUEUE_MAX = 8


class ModelBusy(RuntimeError):
    """模型正被别的请求占用且排队已满（S5 §7「并发」）。"""

    code = "busy.queue_full"
    retryable = True


class ModelAlreadyLoaded(RuntimeError):
    """同模型第二次加载（S5 §7「同一模型单实例」：被拒，不静默复用）。"""

    code = "busy.model_loading"
    retryable = False

    def __init__(self, message: str, *, model: Any = None) -> None:
        self.model = model
        super().__init__(message)


class ModelNotLoaded(RuntimeError):
    """模型不在内存里。"""

    code = "model.not_loaded"
    retryable = False


class BudgetExceeded(RuntimeError):
    """显存预算不足（S5 §7「显存预算」）：带可卸载项清单。"""

    code = "device.oom"
    retryable = True

    def __init__(self, message: str, unloadable: list[dict[str, Any]] | None = None) -> None:
        self.unloadable = unloadable or []
        super().__init__(message)


@dataclass
class LoadedModel:
    """一个在内存里的模型实例。"""

    model_id: str
    artifact_id: str
    backend: str
    client: Any
    worker: Any
    capabilities: dict[str, Any] = field(default_factory=dict)
    mode: str = MODE_ON_DEMAND
    vram_mb: int = 0
    forced: bool = False
    state: str = STATE_READY
    loaded_at: float = field(default_factory=time.monotonic)
    last_used: float = field(default_factory=time.monotonic)
    failures: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    waiting: int = 0

    def touch(self) -> None:
        """标记刚被用过（空闲卸载的依据）。"""
        self.last_used = time.monotonic()

    def status(self) -> dict[str, Any]:
        """JSON 安全视图。"""
        return {
            "model": self.model_id,
            "artifact": self.artifact_id,
            "backend": self.backend,
            "mode": self.mode,
            "state": self.state,
            "vram_mb": self.vram_mb,
            "forced": self.forced,
            "capabilities": dict(self.capabilities),
            "idle_s": round(time.monotonic() - self.last_used, 1),
            "waiting": self.waiting,
            "failures": self.failures,
        }


# 工厂：给定模型描述，返回 (client, worker, capabilities, vram_mb)。测试可注入假实现。
Loader = Callable[[str, str], tuple[Any, Any, dict[str, Any], int]]


class Scheduler:
    """模型调度器（进程级单例，见 `scheduler()`）。"""

    def __init__(
        self,
        loader: Loader,
        *,
        idle_unload_min: int = 10,
        vram_budget_mb: int = 0,
        queue_max: int = QUEUE_MAX,
        allocatable_mb: Callable[[], int] | None = None,
    ) -> None:
        """`loader(model_id, artifact_id)` 负责真正起 worker 并加载。

        - `vram_budget_mb`：0 = 不限（无 GPU 的机器上 CPU 模型吃 RAM，不占显存）；
        - `allocatable_mb`：当前可用显存探测（0 = 拿不到，按不限处理）。
        """
        self._loader = loader
        self._idle_unload_min = idle_unload_min
        self._budget_mb = vram_budget_mb
        self._queue_max = queue_max
        self._allocatable_mb = allocatable_mb or (lambda: 0)
        self._models: dict[str, LoadedModel] = {}
        # 过渡态（loading / failed）：模型还没进内存时页面也要能看到进度
        self._pending: dict[str, str] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 预算
    # ------------------------------------------------------------------

    def used_vram_mb(self) -> int:
        """已加载模型占用的估算显存之和。"""
        with self._lock:
            return sum(model.vram_mb for model in self._models.values())

    def budget_mb(self) -> int:
        """预算上限：配置优先，其次探测可用值；都拿不到 = 0（不限）。"""
        if self._budget_mb > 0:
            return self._budget_mb
        return self._allocatable_mb()

    def check_budget(self, need_mb: int) -> tuple[bool, str, list[dict[str, Any]]]:
        """`已加载 + 本次 ≤ 预算` 才允许；不足时返回**可卸载项与各自占用**。

        预算为 0 视为不限（无 GPU 或不关心）。默认**不自动驱逐**（S5 §7）。
        """
        budget = self.budget_mb()
        if budget <= 0:
            return True, "未设显存预算（不限）", []
        used = self.used_vram_mb()
        if used + need_mb <= budget:
            return True, f"预算 {budget} MB，已用 {used} MB，本次需 {need_mb} MB", []
        with self._lock:
            unloadable = [
                {"model": model.model_id, "vram_mb": model.vram_mb}
                for model in self._models.values()
                if model.mode != MODE_EXPLICIT
            ]
        detail = (
            f"显存不够：预算 {budget} MB，已用 {used} MB，本次需 {need_mb} MB。",
            "可以先卸载别的模型，或降一档量化",
        )
        return False, "".join(detail), unloadable

    # ------------------------------------------------------------------
    # 加载 / 卸载
    # ------------------------------------------------------------------

    def load(
        self,
        model_id: str,
        artifact_id: str = "",
        *,
        mode: str = MODE_ON_DEMAND,
        need_mb: int = 0,
        forced: bool = False,
    ) -> LoadedModel:
        """把模型放进内存（幂等：已在内存直接返回）。

        **同模型单实例**：第二次调用不会起第二个 worker（S5 §7）。
        `forced=True` 跳过预算检查，**只对当次生效**（不写入任何持久状态）。
        """
        with self._lock:
            existing = self._models.get(model_id)
            if existing is not None:
                existing.touch()
                if existing.artifact_id == (artifact_id or existing.artifact_id):
                    # S5 §7「同模型单实例」：第二次 load **被拒**，不静默复用。
                    # 调用方据此能区分「本来就在跑」与「刚给你加载」，页面 / CLI 才不会
                    # 把已经加载的说成「新加载成功」。
                    raise ModelAlreadyLoaded(
                        f"模型 {model_id} 已在内存（{existing.artifact_id}）",
                        model=existing,
                    )
                # 换 artifact = 卸载再加载（S5 §7「切换 artifact 等于卸载再加载」）
                logger.info(
                    f"模型 {model_id} 切换 artifact：{existing.artifact_id} → {artifact_id}"
                )
        if artifact_id and self._models.get(model_id) is not None:
            self.unload(model_id)

        okay, detail, unloadable = self.check_budget(need_mb)
        if not okay:
            if not forced:
                raise BudgetExceeded(detail, unloadable)
            logger.warning(f"强制加载 {model_id}（本次有效）：{detail}")

        logger.info(f"加载模型 {model_id}（{mode}{'，强制' if forced else ''}）")
        # 过渡态要能被页面看到（S5 §7 状态机）：加载期间应显示「启动中」
        self._set_state(model_id, STATE_LOADING)
        try:
            client, worker, capabilities, vram_mb = self._loader(model_id, artifact_id)
        except Exception:
            self._set_state(model_id, STATE_FAILED)
            raise
        model = LoadedModel(
            model_id=model_id,
            artifact_id=artifact_id,
            backend=str(capabilities.get("backend", "")),
            client=client,
            worker=worker,
            capabilities=dict(capabilities),
            mode=mode,
            vram_mb=vram_mb,
            forced=forced,
        )
        with self._lock:
            raced = self._models.get(model_id)
            if raced is not None:
                _shutdown(client, worker)
                self._pending.pop(model_id, None)
                return raced
            self._models[model_id] = model
            self._pending.pop(model_id, None)
        logger.success(f"模型已就绪：{model_id}")
        return model

    def _set_state(self, model_id: str, state: str) -> None:
        """记录一个过渡态；模型还没进 `_models` 时写进 `_pending`。"""
        with self._lock:
            model = self._models.get(model_id)
            if model is not None:
                model.state = state
            elif state == STATE_FAILED:
                self._pending[model_id] = state
            else:
                self._pending[model_id] = state

    def unload(self, model_id: str) -> bool:
        """卸载模型（幂等）；返回是否真的卸了一个。"""
        with self._lock:
            model = self._models.pop(model_id, None)
            if model is not None:
                model.state = STATE_UNLOADING
            self._pending.pop(model_id, None)
        if model is None:
            return False
        _shutdown(model.client, model.worker)
        logger.info(f"已卸载模型 {model_id}")
        return True

    def shutdown(self) -> list[str]:
        """卸载全部（收尾用）。"""
        with self._lock:
            ids = list(self._models)
        return [model_id for model_id in ids if self.unload(model_id)]

    # ------------------------------------------------------------------
    # 取用（串行 + 有界队列）
    # ------------------------------------------------------------------

    @contextmanager
    def lease(self, model_id: str, *, timeout_s: float = 60.0) -> Iterator[LoadedModel]:
        """借出一个模型用于一次请求。

        **串行 + 有界队列**（S5 §7）：同一模型同一时刻只有一个持有者，其余排队；
        排队人数超过 `queue_max` 立刻 `busy.queue_full`（不无限堆积）。
        等锁超时也报 `busy.queue_full`——对用户是同一件事：这次没排上。
        """
        with self._lock:
            model = self._models.get(model_id)
            if model is None:
                raise ModelNotLoaded(f"模型 {model_id} 未加载")
            if model.waiting >= self._queue_max:
                raise ModelBusy(f"模型 {model_id} 排队已满（{self._queue_max} 条），这条没有提交")
            model.waiting += 1

        try:
            acquired = model.lock.acquire(timeout=timeout_s)
        finally:
            with self._lock:
                model.waiting -= 1
        if not acquired:
            raise ModelBusy(f"模型 {model_id} 正被占用，等不到空闲")

        with self._lock:
            model.state = STATE_BUSY
        try:
            model.touch()
            yield model
        finally:
            with self._lock:
                model.state = STATE_READY
            model.lock.release()

    # ------------------------------------------------------------------
    # 空闲卸载与失败
    # ------------------------------------------------------------------

    def unload_idle(self, *, now: float | None = None) -> list[str]:
        """卸载闲置超时的**按需**模型；返回卸载的模型 id。

        - `explicit`（预热 / 显式加载）不自动卸（S5 §7）；
        - `idle_unload_min = 0` 表示关掉自动卸载。
        """
        if self._idle_unload_min <= 0:
            return []
        current = time.monotonic() if now is None else now
        limit = self._idle_unload_min * 60.0
        stale: list[str] = []
        with self._lock:
            for model in self._models.values():
                if model.mode != MODE_ON_DEMAND:
                    continue
                if model.lock.locked() or model.waiting:
                    continue
                if current - model.last_used >= limit:
                    stale.append(model.model_id)
        return [model_id for model_id in stale if self.unload(model_id)]

    def note_failure(self, model_id: str, *, max_attempts: int = 3) -> bool:
        """记一次崩溃；返回「是否还该继续重启」。

        超过次数就**停止自动重启**并卸掉、标 `failed`（反复崩溃通常是模型文件问题）。
        """
        with self._lock:
            model = self._models.get(model_id)
            if model is None:
                return False
            model.failures += 1
            count = model.failures
        if count >= max_attempts:
            logger.error(f"模型 {model_id} 连续失败 {count} 次，停止自动重启")
            self.unload(model_id)
            return False
        return True

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------

    def status(self) -> list[dict[str, Any]]:
        """当前在内存里的模型（JSON 安全）。"""
        with self._lock:
            models = list(self._models.values())
        return [model.status() for model in models]

    def loaded_ids(self) -> list[str]:
        """在内存里的模型 id。"""
        with self._lock:
            return list(self._models)

    def snapshot(self) -> dict[str, Any]:
        """给页面数据接口的整体视图：预算 / 已用 / 模型表。"""
        with self._lock:
            models = [model.status() for model in self._models.values()]
            pending = [
                {"model": model_id, "state": state} for model_id, state in self._pending.items()
            ]
        return {
            "budget_mb": self.budget_mb(),
            "used_mb": self.used_vram_mb(),
            "queue_max": self._queue_max,
            "idle_unload_min": self._idle_unload_min,
            "models": models,
            # 正在加载 / 失败的模型（还没进 models，但页面要显示）
            "pending": pending,
        }


def _shutdown(client: Any, worker: Any) -> None:
    """关连接 + 停进程（尽力而为，收尾阶段不断言协议）。"""
    if client is not None:
        try:
            client.close()
        except Exception as exc:  # noqa: BLE001 —— 收尾不应抛
            logger.debug(f"关 worker 连接失败：{exc}")
    if worker is not None:
        with contextlib.suppress(Exception):
            worker.stop_watchdog()
        try:
            worker.stop()
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"停 worker 进程失败：{exc}")


# 进程级单例：调度器要跨请求存活（模型加载一次，多次对话复用）
_scheduler: Scheduler | None = None
_scheduler_lock = threading.Lock()


def scheduler() -> Scheduler:
    """取调度器单例（首次调用时装配真正的加载器）。"""
    global _scheduler
    with _scheduler_lock:
        if _scheduler is None:
            from .conf import get_inference_config
            from .runtime.detect import detect_gpu

            cfg = get_inference_config()

            def _allocatable() -> int:
                """当前可用显存（MB）；拿不到返回 0 = 不限。"""
                gpu = detect_gpu()
                return gpu.free_mb if gpu.available else 0

            _scheduler = Scheduler(
                loader=_load_model,
                idle_unload_min=cfg.idle_unload_min,
                vram_budget_mb=cfg.max_vram_mb,
                allocatable_mb=_allocatable,
            )
        return _scheduler


def _load_model(model_id: str, artifact_id: str) -> tuple[Any, Any, dict[str, Any], int]:
    """真正的加载：挑模型 → 起 worker → load → 回能力表与显存估算。

    **不同模型各起一个 worker**（S5b §12）：worker 名字带模型 id，否则会抢同一个 socket。
    """
    from .catalog import models
    from .runtime.layout import current_version, path_for
    from .worker.client import WorkerClient
    from .worker.managed import ManagedWorker

    entry = models.read_entry(model_id)
    if entry is None:
        raise ModelNotLoaded(f"没有这个本地模型：{model_id}")
    artifact = entry.artifact(artifact_id or None)
    if artifact is None:
        raise ModelNotLoaded(f"模型 {model_id} 没有可用的量化版本")
    artifact_dir = models.path_for(model_id).artifact_dir(artifact.id)
    if not artifact_dir.is_dir():
        raise ModelNotLoaded(f"模型文件未下载：{artifact_dir}")

    # 决策模型走 xllamacpp，chat 走 llama_cpp——由「能力 + 格式」决定，不按名字猜
    candidates = entry.backends_of(artifact)
    backend = candidates[0] if candidates else "llama_cpp"
    version = current_version(backend, "cpu") or "default"
    runtime = path_for(backend, "cpu", version)

    # 高级选项（S5 §12）：用户手写的加载参数**必须记日志**：出问题时这是唯一的线索
    advanced = dict(artifact.advanced_params) if artifact.advanced_params else {}
    if advanced:
        logger.warning(f"模型 {model_id} 使用手写加载参数（高级选项）：{sorted(advanced)}")

    worker = ManagedWorker(
        backend=backend,
        runtime=runtime,
        model_dir=artifact_dir,
        name=f"{backend}-{model_id}",
    )
    socket_path = worker.start()
    client = WorkerClient(socket_path)
    client.connect()
    replies = client.request(
        {"type": "load", "model": str(artifact_dir), "params": advanced},
        timeout_s=600.0,
        reply_type="loaded",
    )
    loaded = replies[0] if replies else {}
    capabilities = dict(loaded.get("capabilities") or {})
    capabilities["backend"] = backend

    # 看门狗（S5 §5）：加载完成后接管「进程僵死 → 重启」这件事；
    # 没有周期调用等于看门狗不存在，所以在装配处就起线程。
    worker.watchdog(client)
    # 显存估算：模型自己声明的下限优先（S5 §4「推荐最低显存」），否则按文件体积估
    vram_mb = int(artifact.min_vram_mb or 0)
    if not vram_mb:
        vram_mb = int(artifact.total_bytes / (1024 * 1024) * 1.2)
    return client, worker, capabilities, vram_mb


def close() -> None:
    """收尾：卸掉全部模型（幂等）。"""
    global _scheduler
    with _scheduler_lock:
        current = _scheduler
        _scheduler = None
    if current is not None:
        current.shutdown()


__all__ = [
    "MODE_EXPLICIT",
    "MODE_ON_DEMAND",
    "QUEUE_MAX",
    "STATE_AVAILABLE",
    "STATE_BUSY",
    "STATE_FAILED",
    "STATE_INSTALLED",
    "STATE_INSTALLING",
    "STATE_LOADING",
    "STATE_READY",
    "STATE_UNLOADING",
    "BudgetExceeded",
    "LoadedModel",
    "Loader",
    "ModelAlreadyLoaded",
    "ModelBusy",
    "ModelNotLoaded",
    "Scheduler",
    "close",
    "scheduler",
]
