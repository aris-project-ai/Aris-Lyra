"""S5b T4/T6：受管 worker 进程与 embedding 门面（不依赖真模型）。

真模型用例（下载 Granite）放在 integration 档；这里只守**进程与接线**：
命令拼装、孤儿清理、socket 权限、以及 inference 关闭时 `store.embed` 的可读降级。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from aris.inference.runtime.layout import path_for, worker_run_dir
from aris.inference.worker.managed import ManagedWorker, _pid_is_our_worker, cleanup_orphans


def test_worker_script_exists() -> None:
    """worker 入口必须是**自包含脚本**（worker venv 里没有 aris 包）。"""
    import ast

    worker = ManagedWorker(backend="onnx_runtime", runtime=path_for("onnx_runtime", "cpu", "x"))
    script = worker.worker_script
    assert script.is_file()
    tree = ast.parse(script.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert not [name for name in imported if name == "aris" or name.startswith("aris.")]


def test_worker_script_compiles() -> None:
    """worker 脚本能被 Python 解析（它不在 packge 里，py_compile 是唯一防线）。"""
    worker = ManagedWorker(backend="onnx_runtime", runtime=path_for("onnx_runtime", "cpu", "x"))
    result = subprocess.run(
        [sys.executable, "-m", "py_compile", str(worker.worker_script)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_command_uses_isolated_interpreter(tmp_path: Path) -> None:
    target = path_for("onnx_runtime", "cpu", "1.0.0", root=tmp_path)
    worker = ManagedWorker(
        backend="onnx_runtime", runtime=target, model_dir=tmp_path / "artifact", name="t"
    )
    cmd = worker.command()
    assert cmd[0] == str(target.python)  # 用 runtime 的解释器，不是主进程的
    assert cmd[1] == str(worker.worker_script)
    assert "--backend" in cmd and "onnx_runtime" in cmd
    assert "--socket" in cmd
    assert "--model" in cmd


def test_command_omits_model_when_unset(tmp_path: Path) -> None:
    target = path_for("llama_cpp", "cpu", "1.0.0", root=tmp_path)
    worker = ManagedWorker(backend="llama_cpp", runtime=target, name="t")
    assert "--model" not in worker.command()


def test_env_carries_no_secrets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """S5 §12：worker 环境变量只传必要项，不含任何 API key。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))
    target = path_for("onnx_runtime", "cpu", "1.0.0", root=tmp_path)
    worker = ManagedWorker(backend="onnx_runtime", runtime=target, name="t")
    env = worker._env()
    assert "DEEPSEEK_API_KEY" not in env
    assert all("sk-" not in value for value in env.values())
    # 缓存收进 data/，不落用户主目录
    assert env["HF_HOME"].startswith(str(tmp_path))


def test_start_rejects_missing_runtime(tmp_path: Path) -> None:
    target = path_for("onnx_runtime", "cpu", "1.0.0", root=tmp_path)
    worker = ManagedWorker(backend="onnx_runtime", runtime=target, name="t")
    with pytest.raises(Exception) as excinfo:
        worker.start()
    assert "运行时不可用" in str(excinfo.value)


def test_start_fails_fast_when_worker_exits(tmp_path: Path) -> None:
    """解释器存在但脚本起不来：必须带输出报错，不能干等超时。"""
    target = path_for("onnx_runtime", "cpu", "1.0.0", root=tmp_path)
    (target.venv / "bin").mkdir(parents=True)
    fake = target.venv / "bin" / "python"
    fake.write_text("#!/bin/sh\necho boom >&2\nexit 3\n", encoding="utf-8")
    fake.chmod(0o755)

    worker = ManagedWorker(backend="onnx_runtime", runtime=target, name="t")
    monkeypatch_env = os.environ.get("ARIS_DATA_DIR")
    try:
        os.environ["ARIS_DATA_DIR"] = str(tmp_path)
        with pytest.raises(Exception) as excinfo:
            worker.start()
    finally:
        if monkeypatch_env is None:
            os.environ.pop("ARIS_DATA_DIR", None)
        else:
            os.environ["ARIS_DATA_DIR"] = monkeypatch_env
    assert "退出" in str(excinfo.value)


def test_cleanup_orphans_removes_stale_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ARIS_DATA_DIR", str(tmp_path))
    run_dir = worker_run_dir()
    run_dir.mkdir(parents=True)
    pid_file = run_dir / "ghost.pid"
    sock_file = run_dir / "ghost.sock"
    pid_file.write_text("999999", encoding="utf-8")  # 几乎不可能存在的 pid
    sock_file.write_text("", encoding="utf-8")
    removed = cleanup_orphans()
    assert str(pid_file) in removed
    assert not pid_file.exists()
    assert not sock_file.exists()


def test_pid_is_our_worker_rejects_foreign_process() -> None:
    """pid 复用防护：命令行不是我们的 worker 就不认。"""
    assert _pid_is_our_worker(os.getpid()) is False
    assert _pid_is_our_worker(999999) is False


def test_store_embed_degrades_when_inference_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """inference 关闭时 `store.embed` 给可操作错误，不是 ServiceMissing。"""
    import aris.core
    from aris.store import _embed
    from aris.store.embedding import EmbeddingError

    # `store` 在函数内 `from ..core import has_service`，故补丁打在 core 包上
    monkeypatch.setattr(aris.core, "has_service", lambda name: False)
    with pytest.raises(EmbeddingError) as excinfo:
        _embed(["hello"])
    assert "inference" in str(excinfo.value)


def test_inference_embed_delegates_to_worker_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """`inference.embed` 走 service 单例，不是自己造一套。"""
    from aris.inference import embed as embed_module

    calls: list[list[str]] = []

    class FakeService:
        def embed(self, texts: list[str]) -> list[list[float]]:
            calls.append(texts)
            return [[1.0, 2.0] for _ in texts]

    monkeypatch.setattr(embed_module, "_service", FakeService())
    assert embed_module.embed(["a", "b"]) == [[1.0, 2.0], [1.0, 2.0]]
    assert calls == [["a", "b"]]


def test_embed_empty_does_not_load(monkeypatch: pytest.MonkeyPatch) -> None:
    """空输入不触发加载（避免建表时白起一个 worker）。"""
    from aris.inference.embed import EmbeddingService

    service = EmbeddingService()
    assert service.embed([]) == []
