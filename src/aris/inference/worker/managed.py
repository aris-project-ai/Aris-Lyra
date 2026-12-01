"""受管 worker 进程：起 / 停 / 重启 / 孤儿清理（S5 §5「看门狗」/ §12「孤儿清理」）。

与 `worker/client.py` 分工：**client 管协议**，这里管**进程**——命令行、socket 路径、
pid 文件、崩溃退避重启、残留清理。

worker 用 `runtime/` 里的隔离解释器跑 `worker/main.py`（该文件是**自包含脚本**，
不 import 主进程的 `aris` 包），因此不需要往 worker venv 里装 aris。
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

from ..runtime.layout import RuntimePath, worker_run_dir

# 看门狗节奏（S5 §5）：5 s 一次 ping，连续 3 次无 pong 判僵死
PING_INTERVAL_S = 5.0

# 退避序列（S5 §12）：2 / 8 / 30 秒，超过次数就停手（反复崩溃通常是模型文件问题）
BACKOFF_S: tuple[float, ...] = (2.0, 8.0, 30.0)

# 启动后等 socket 出现的超时（秒）：模型加载可能在这一步之后，故只等 socket
STARTUP_TIMEOUT_S = 60.0

# 停止时的宽限（秒）：先 SIGTERM，超时再 SIGKILL
STOP_TIMEOUT_S = 10.0

# CPU 推理降优先级的幅度（nice +5，S5 §12）
WORKER_NICE = 5


class WorkerLaunchError(RuntimeError):
    """worker 进程起不来：`code` 落在 `worker.*` 命名空间。"""

    code = "worker.launch_failed"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        if code is not None:
            self.code = code
        super().__init__(message)


@dataclass
class ManagedWorker:
    """一个受管 worker 进程（同一时间只允许一个）。"""

    backend: str
    runtime: RuntimePath
    model_dir: Path | None = None
    name: str = ""
    process: subprocess.Popen[bytes] | None = None
    restarts: int = 0
    # 第一次重启的时刻：用来实现 `restart_window_s`（窗口外的计数不算数）
    _first_restart_at: float = 0.0
    logs: list[str] = field(default_factory=list)
    _watchdog_stop: threading.Event = field(default_factory=threading.Event, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        """补默认名字：`<backend>-<主进程 pid>`，避免多实例同名 socket。"""
        if not self.name:
            self.name = f"{self.backend}-{os.getpid()}"

    # ------------------------------------------------------------------
    # 路径
    # ------------------------------------------------------------------

    @property
    def socket_path(self) -> Path:
        """`<runtime>/run/<name>.sock`。"""
        return worker_run_dir() / f"{self.name}.sock"

    @property
    def pid_path(self) -> Path:
        """`<runtime>/run/<name>.pid`（仅用于诊断，不是锁）。"""
        return worker_run_dir() / f"{self.name}.pid"

    @property
    def worker_script(self) -> Path:
        """worker 入口脚本（主进程源码树里的自包含文件）。"""
        return Path(__file__).resolve().parent / "main.py"

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def command(self) -> list[str]:
        """拼启动命令（隔离解释器 + 自包含入口脚本）。"""
        cmd = [
            str(self.runtime.python),
            str(self.worker_script),
            "--backend",
            self.backend,
            "--socket",
            str(self.socket_path),
        ]
        if self.model_dir is not None:
            cmd.extend(["--model", str(self.model_dir)])
        return cmd

    def start(self) -> Path:
        """启动 worker 并等 socket 就绪，返回 socket 路径。幂等：已在跑就直接返回。"""
        with self._lock:
            if self.process is not None and self.process.poll() is None:
                return self.socket_path
            if not self.runtime.python.is_file():
                raise WorkerLaunchError(
                    f"运行时不可用：{self.runtime.python}；先跑 `aris inference runtime install`",
                    code="runtime.broken",
                )
            self._cleanup_stale()
            worker_run_dir().mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(worker_run_dir(), 0o700)  # S5 §12：目录 0700
            except OSError as exc:
                logger.warning(f"运行目录权限设置失败：{exc}")

            env = self._env()
            logger.info(f"启动 worker：{self.backend}（{self.runtime.dir}）")
            # S5 §12：worker 与主进程同用户、不提权；umask 077 让日志与临时文件默认他人不可读
            previous_umask = os.umask(0o077)
            try:
                self.process = subprocess.Popen(
                    self.command(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=env,
                    start_new_session=True,  # 独立进程组：Ctrl-C 只打主进程
                    # CPU 推理降优先级（S5 §12）：别把整机打满导致主进程与 WebUI 卡顿
                    preexec_fn=_lower_priority if sys.platform == "linux" else None,
                )
            finally:
                os.umask(previous_umask)
            self._write_pid()
            self._wait_for_socket()
            return self.socket_path

    def _env(self) -> dict[str, str]:
        """worker 环境：**不传任何 API key**（S5 §12「权限边界」）。

        `trust_remote_code` 相关变量也**不传**：S5 §12 硬规则——该开关只能由内置适配器
        携带，社区 / 自定义模型默认不开；worker 侧没有任何路径能把它打开。
        """
        from ...infra import paths

        data = paths.data_root()
        return {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(data / ".home"),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HF_HOME": str(data / "models" / ".hf"),
            "XDG_CACHE_HOME": str(data / ".cache"),
        }

    def _write_pid(self) -> None:
        """写 pid 文件（诊断用；真正的存活判断靠进程对象与 socket）。"""
        if self.process is None:
            return
        try:
            self.pid_path.write_text(str(self.process.pid), encoding="utf-8")
        except OSError as exc:
            logger.warning(f"写 pid 文件失败：{exc}")

    def _wait_for_socket(self) -> None:
        """等 socket 出现；进程提前退出就带输出报错。"""
        deadline = time.monotonic() + STARTUP_TIMEOUT_S
        while time.monotonic() < deadline:
            if self.socket_path.exists():
                return
            assert self.process is not None
            code = self.process.poll()
            if code is not None:
                output = self._drain_output()
                raise WorkerLaunchError(
                    f"worker 启动即退出（退出码 {code}）：{output or '无输出'}",
                    code="worker.launch_failed",
                )
            time.sleep(0.05)
        raise WorkerLaunchError(
            f"worker 在 {STARTUP_TIMEOUT_S}s 内没有建出 socket：{self.socket_path}",
            code="worker.timeout",
        )

    def _drain_output(self) -> str:
        """读走已缓冲的 stdout（进程已退出时可用）。"""
        if self.process is None or self.process.stdout is None:
            return ""
        try:
            chunks: list[bytes] = []
            while True:
                chunk = self.process.stdout.readline()
                if not chunk:
                    break
                chunks.append(chunk)
            text = b"".join(chunks).decode("utf-8", "replace").strip()
        except OSError, ValueError:
            return ""
        if text:
            self.logs.append(text)
        return text

    def stop(self, *, timeout_s: float = STOP_TIMEOUT_S) -> bool:
        """停 worker：SIGTERM → 超时 SIGKILL；清理 socket / pid。"""
        with self._lock:
            process = self.process
            if process is None:
                self._cleanup_stale()
                return False
            if process.poll() is None:
                self._signal(process, signal.SIGTERM)
                try:
                    process.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    logger.warning(f"worker 未在 {timeout_s}s 内退出，强制结束")
                    self._signal(process, signal.SIGKILL)
                    try:
                        process.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        logger.error("worker 强制结束后仍未退出（可能有僵尸子进程）")
            self.process = None
            self._cleanup_stale()
            return True

    @staticmethod
    def _signal(process: subprocess.Popen[bytes], sig: int) -> None:
        """向 worker 的进程组发信号（`start_new_session=True` 的后代一并结束）。"""
        try:
            os.killpg(os.getpgid(process.pid), sig)
        except ProcessLookupError, PermissionError, OSError:
            with contextlib.suppress(ProcessLookupError, OSError):
                process.send_signal(sig)

    def _cleanup_stale(self) -> None:
        """清理残留 socket / pid（对齐 PG 的同类教训，S5 §5）。"""
        for path in (self.socket_path, self.pid_path):
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                logger.debug(f"清理 {path} 失败：{exc}")

    def alive(self) -> bool:
        """进程还活着吗。"""
        return self.process is not None and self.process.poll() is None

    def watchdog(
        self,
        client: Any,
        *,
        on_dead: Any = None,
        window_s: float = 0.0,
    ) -> None:
        """起一个看门狗线程（S5 §5「版本协商与看门狗」）。

        `5s` 一次判断、连续 3 次无 pong 判僵死；僵死后按退避重启，
        超出次数就回调 `on_dead`（调用方据此标 `failed`），**不再自动重启**。
        没有周期调用 = 看门狗等于不存在，所以这里由 worker 自己带线程。
        """

        def _loop() -> None:
            while self.alive() and not self._watchdog_stop.is_set():
                if self._watchdog_stop.wait(PING_INTERVAL_S):
                    return
                if not self.alive():
                    break
                try:
                    ok = client.check_alive()
                except Exception as exc:  # noqa: BLE001 —— 看门狗自己不能崩
                    logger.debug(f"看门狗检查失败：{exc}")
                    ok = False
                if ok:
                    continue
                logger.warning(f"worker {self.name} 判僵死，尝试重启")
                try:
                    self.restart(window_s=window_s)
                except Exception as exc:  # noqa: BLE001
                    logger.error(f"worker 重启失败：{exc}")
                    if on_dead is not None:
                        on_dead(self)
                    return

        threading.Thread(target=_loop, name=f"watchdog-{self.name}", daemon=True).start()

    def stop_watchdog(self) -> None:
        """停看门狗（收尾时调用，避免它去重启一个正要停的 worker）。"""
        self._watchdog_stop.set()

    def restart(self, *, window_s: float = 0.0) -> Path:
        """重启（带退避）；调用方负责在次数用尽后标记 failed。

        `window_s`：重启计数的统计窗口（S5 §12 的 `restart_window_s`）。
        窗口外的旧计数不算数——一次偶发崩溃不该在半小时后还压着配额。
        """
        now = time.monotonic()
        if window_s > 0 and self._first_restart_at and now - self._first_restart_at > window_s:
            logger.debug("重启统计窗口已过，计数归零")
            self.restarts = 0
            self._first_restart_at = 0.0
        if not self.restarts:
            self._first_restart_at = now

        index = min(self.restarts, len(BACKOFF_S) - 1)
        delay = BACKOFF_S[index]
        self.restarts += 1
        logger.warning(f"worker 第 {self.restarts} 次重启（等待 {delay}s）")
        self.stop()
        time.sleep(delay)
        return self.start()

    def status(self) -> dict[str, Any]:
        """JSON 安全状态（给页面数据接口用）。"""
        return {
            "name": self.name,
            "backend": self.backend,
            "runtime": str(self.runtime.dir),
            "socket": str(self.socket_path),
            "pid": self.process.pid if self.process is not None else 0,
            "alive": self.alive(),
            "restarts": self.restarts,
            "model": str(self.model_dir) if self.model_dir else "",
        }


def _lower_priority() -> None:  # pragma: no cover —— 在子进程里执行
    """子进程 preexec：把 nice 降到 +5（S5 §12「CPU 推理给 worker 加 nice」）。

    在 `preexec_fn` 里做而不是启动后调 `os.nice`：中间那段已经全速跑过了。
    """
    # 降不了优先级也要能跑（容器里可能不允许调 nice）
    with contextlib.suppress(OSError):
        os.nice(WORKER_NICE)


def cleanup_orphans() -> list[str]:
    """启动时清理残留 socket / pid：进程不在的才算孤儿（S5 §12）。"""
    run_dir = worker_run_dir()
    if not run_dir.is_dir():
        return []
    removed: list[str] = []
    for pid_file in sorted(run_dir.glob("*.pid")):
        socket_file = pid_file.with_suffix(".sock")
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except OSError, ValueError:
            pid = 0
        if pid and _pid_is_our_worker(pid):
            logger.warning(f"worker 仍在运行（pid {pid}），不清理 {pid_file.name}")
            continue
        for path in (pid_file, socket_file):
            try:
                path.unlink(missing_ok=True)
                removed.append(str(path))
            except OSError:
                continue
    return removed


def _pid_is_our_worker(pid: int) -> bool:
    """pid 存活**且**命令行仍是本项目的 worker（防 pid 复用误判）。"""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    text = raw.replace(b"\x00", b" ").decode("utf-8", "replace")
    return "worker/main.py" in text or "aris-inference-worker" in text


__all__ = [
    "BACKOFF_S",
    "STARTUP_TIMEOUT_S",
    "STOP_TIMEOUT_S",
    "ManagedWorker",
    "WorkerLaunchError",
    "cleanup_orphans",
]
