"""归档读写：tar + zstd / gzip 流式打包与解包（S3）。

规则（`docs/process/v1.0.0-plan.md` §3.4）：

- 默认 **`tar.zst`（zstd -3）**；**没有 zstd 时自动退 `.tar.gz`**；
- 默认**排除可重建内容** `pg/` `bin/` `models/`（`--full` 才全量）；
- 打包时**自动排除备份目录本身**（`<data>/backups/`），否则越备越大；
- 110 s 无进展判卡死（`STALL_SECONDS`）——用「读到的字节数没变」近似；
- 全程用流式管道，不把整包读进内存。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .models import (
    COMPRESSION_GZIP,
    COMPRESSION_ZSTD,
    BackupError,
)

# 可重建内容：默认不备份（换机后自动重新获取 / 重算）。
# 与 infra/paths.py 的 REBUILDABLE_PATHS 同口径，外加工具链/下载缓存：
# - pg / bin / models：便携 PG、可执行文件、embedding 模型
# - pg-pkgs / pg-root：micromamba 下载缓存与安装根
# - .uv-cache / .npm-cache / .pnpm-store / .pnpm-home：开发与构建缓存
# - preview：本地页面预览产物
REBUILDABLE_PATHS: tuple[str, ...] = (
    "pg",
    "bin",
    "models",
    "pg-pkgs",
    "pg-root",
    ".uv-cache",
    ".npm-cache",
    ".pnpm-store",
    ".pnpm-home",
    "preview",
)

# 打包时永远排除（备份目录自身 + 临时文件）
ALWAYS_EXCLUDED: tuple[str, ...] = (
    "backups",
    "backup",  # WebUI 配置改动留的旧备份目录
    "*.part",
    "*.tmp",
)

# 兜底压缩格式的扩展名
_SUFFIX = {COMPRESSION_ZSTD: ".tar.zst", COMPRESSION_GZIP: ".tar.gz"}

# 「无进展」判卡死的阈值（秒）
STALL_SECONDS = 110.0


def zstd_available() -> bool:
    """机器上有没有 `zstd`（没有就退 gzip）。"""
    return shutil.which("zstd") is not None


def pick_compression(preferred: str) -> str:
    """按偏好选压缩方式；zstd 不可用时退 gzip。"""
    if preferred == COMPRESSION_GZIP:
        return COMPRESSION_GZIP
    return COMPRESSION_ZSTD if zstd_available() else COMPRESSION_GZIP


def archive_suffix(compression: str) -> str:
    """压缩方式对应的包名后缀。"""
    return _SUFFIX.get(compression, ".tar.zst")


def compression_of(path: Path) -> str:
    """从包名推压缩方式（恢复时用）。"""
    name = path.name
    if name.endswith(".tar.zst"):
        return COMPRESSION_ZSTD
    if name.endswith(".tar.gz"):
        return COMPRESSION_GZIP
    raise BackupError(f"不认识的备份包格式：{name}（只支持 .tar.zst / .tar.gz）")


def _gzip_or_zstd_cmd(compression: str, *, decompress: bool) -> list[str]:
    if compression == COMPRESSION_ZSTD:
        if not zstd_available():
            raise BackupError("当前机器没有 zstd，无法读写 .tar.zst（可用 .tar.gz）")
        return ["zstd", "-d", "-c"] if decompress else ["zstd", "-3", "-T0", "-c", "-q"]
    return ["gzip", "-dc"] if decompress else ["gzip", "-c"]


def _tar_exclude_args(excluded: tuple[str, ...]) -> list[str]:
    args: list[str] = []
    for name in excluded:
        args.extend(["--exclude", f"./{name}"])
    return args


class _Progress:
    """按「读到的字节数是否变化」做无进展检测，并回调进度。"""

    def __init__(self, total: int, on_progress: Callable[[int, int], None] | None) -> None:
        self.total = total
        self.done = 0
        self.on_progress = on_progress
        self._last_change = time.monotonic()
        self._last_done = 0
        self._lock = threading.Lock()

    def advance(self, chunk: int) -> None:
        with self._lock:
            self.done += chunk
            if self.done != self._last_done:
                self._last_done = self.done
                self._last_change = time.monotonic()
        if self.on_progress is not None:
            self.on_progress(self.done, self.total)

    def check_stall(self) -> None:
        """超过 `STALL_SECONDS` 没有进展 → 判卡死。"""
        if time.monotonic() - self._last_change > STALL_SECONDS:
            raise BackupError(f"打包 {STALL_SECONDS:.0f} 秒无进展，判定卡死，已中止")


def _should_skip(name: str, excluded: tuple[str, ...]) -> bool:
    """名字是否命中排除项（支持 `*` 通配，如 `*.part`）。"""
    from fnmatch import fnmatch

    return any(fnmatch(name, pattern) for pattern in excluded)


def _dir_stats(root: Path, excluded: tuple[str, ...]) -> tuple[int, int]:
    """统计待打包的文件数与总字节（用于进度百分比），跳过排除项。"""
    count = 0
    total = 0
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not _should_skip(d, excluded)]
        for name in files:
            if _should_skip(name, excluded):
                continue
            try:
                total += (Path(current) / name).stat().st_size
                count += 1
            except OSError:
                continue
    return count, total


def create_archive(
    data_dir: Path,
    output: Path,
    *,
    compression: str,
    excluded: tuple[str, ...],
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[int, int, str]:
    """把 `data_dir` 打成 `output`，返回 (文件数, 总字节, payload_sha256)。

    `payload_sha256` 是**未压缩 tar 流**的摘要，恢复时可先校验再解包。
    """
    if not data_dir.is_dir():
        raise BackupError(f"数据目录不存在：{data_dir}")
    file_count, total_bytes = _dir_stats(data_dir, excluded)
    progress = _Progress(total_bytes, on_progress)
    digest = hashlib.sha256()

    tmp = output.with_name(output.name + ".part")
    tmp.parent.mkdir(parents=True, exist_ok=True)

    tar_cmd = ["tar", "-cf", "-", *_tar_exclude_args(excluded), "-C", str(data_dir), "."]
    comp_cmd = _gzip_or_zstd_cmd(compression, decompress=False)

    with tmp.open("wb") as out, tempfile.TemporaryFile() as tar_err:
        # tar 的 stderr 用临时文件接：不读的话大目录会写满管道、tar 卡住
        tar_proc = subprocess.Popen(tar_cmd, stdout=subprocess.PIPE, stderr=tar_err)
        assert tar_proc.stdout is not None
        comp_proc = subprocess.Popen(
            comp_cmd, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.PIPE
        )
        assert comp_proc.stdin is not None
        try:
            while True:
                chunk = tar_proc.stdout.read(1 << 20)
                if not chunk:
                    break
                digest.update(chunk)
                comp_proc.stdin.write(chunk)
                progress.advance(len(chunk))
                progress.check_stall()
            comp_proc.stdin.close()
        except BackupError:
            tar_proc.kill()
            comp_proc.kill()
            tmp.unlink(missing_ok=True)
            raise
        finally:
            tar_proc.wait()
            comp_proc.wait()
            tar_proc.stdout.close()

    if tar_proc.returncode not in (0, None):
        tar_err.seek(0)
        err = tar_err.read()[-2000:]
        tmp.unlink(missing_ok=True)
        raise BackupError(f"打包失败（tar={tar_proc.returncode}）：{err.decode(errors='replace')}")
    if comp_proc.returncode not in (0, None):
        tmp.unlink(missing_ok=True)
        raise BackupError(f"打包失败（压缩退出码 {comp_proc.returncode}）")

    tmp.replace(output)
    return file_count, total_bytes, digest.hexdigest()


def extract_archive(
    archive: Path,
    dest: Path,
    *,
    compression: str,
    verify_sha256: str | None = None,
) -> tuple[int, str]:
    """把 `archive` 解到 `dest`，返回 (解出的文件数, 计算出的 payload_sha256)。

    先解到 `dest` 旁边的临时目录，成功后整体替换——失败不污染现有数据。
    """
    if not archive.is_file():
        raise BackupError(f"备份包不存在：{archive}")
    staging = dest.with_name(dest.name + ".restore-tmp")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    digest = hashlib.sha256()
    comp_proc = subprocess.Popen(
        _gzip_or_zstd_cmd(compression, decompress=True),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert comp_proc.stdin is not None and comp_proc.stdout is not None
    comp_stdin = comp_proc.stdin
    tar_proc = subprocess.Popen(
        ["tar", "-xf", "-", "-C", str(staging)], stdin=subprocess.PIPE, stderr=subprocess.PIPE
    )
    assert tar_proc.stdin is not None
    try:
        # 压缩包 → 解压进程；解压结果边算 sha256 边喂 tar
        def _feed() -> None:
            with archive.open("rb") as source:
                while chunk := source.read(1 << 20):
                    comp_stdin.write(chunk)
            comp_stdin.close()

        feeder = threading.Thread(target=_feed, name="backup-feed", daemon=True)
        feeder.start()
        try:
            while True:
                chunk = comp_proc.stdout.read(1 << 20)
                if not chunk:
                    break
                digest.update(chunk)
                tar_proc.stdin.write(chunk)
            tar_proc.stdin.close()
        finally:
            feeder.join()
        tar_proc.wait()
        comp_proc.wait()
    except OSError as exc:
        tar_proc.kill()
        comp_proc.kill()
        raise BackupError(f"解包失败：{exc}") from exc

    if tar_proc.returncode not in (0, None) or comp_proc.returncode not in (0, None):
        shutil.rmtree(staging, ignore_errors=True)
        raise BackupError(f"解包失败（tar={tar_proc.returncode}，解压={comp_proc.returncode}）")

    count = sum(len(files) for _, _, files in os.walk(staging))
    if verify_sha256 and digest.hexdigest() != verify_sha256:
        shutil.rmtree(staging, ignore_errors=True)
        raise BackupError("备份包校验失败（sha256 不一致），已放弃恢复")

    # 解到临时目录成功后再整体换到目标位置：失败不污染现有数据
    if dest.exists():
        shutil.rmtree(dest)
    staging.rename(dest)
    return count, digest.hexdigest()


__all__ = [
    "ALWAYS_EXCLUDED",
    "REBUILDABLE_PATHS",
    "STALL_SECONDS",
    "archive_suffix",
    "compression_of",
    "create_archive",
    "extract_archive",
    "pick_compression",
    "zstd_available",
]
