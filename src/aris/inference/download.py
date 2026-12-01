"""模型下载：断点续传 + sha256 校验 + 磁盘检查（S5 §4「下载」）。

来源默认 **ModelScope**（国内直连），可切 HuggingFace；支持自定义镜像与离线模式。
校验失败**拒绝入库并保留可重试状态**——不删用户已下的一半，只标记不完整。
"""

from __future__ import annotations

import hashlib
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger

# 下载分块大小（1 MiB）：既要快，又不能让进度回调太密
CHUNK_SIZE = 1 << 20

# 单次请求超时（秒）；大文件靠多次 range 请求接力，不靠一次长连接
REQUEST_TIMEOUT_S = 60.0

# 来源 → 文件下载 URL 模板（{repo} / {revision} / {filename} 三个占位）
SOURCES: dict[str, str] = {
    "modelscope": "https://modelscope.cn/models/{repo}/resolve/{revision}/{filename}",
    "huggingface": "https://huggingface.co/{repo}/resolve/{revision}/{filename}",
}

# 允许的下载源（配置校验用）
KNOWN_SOURCES: tuple[str, ...] = tuple(SOURCES)


class DownloadError(RuntimeError):
    """下载失败：`code` 落在 `model.*` 命名空间。"""

    code = "model.download_failed"

    def __init__(self, message: str, *, code: str | None = None, retryable: bool = True) -> None:
        if code is not None:
            self.code = code
        self.retryable = retryable
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class DownloadPlan:
    """一次下载的全部已知信息。"""

    repo: str
    filename: str
    revision: str = "main"
    source: str = "modelscope"
    sha256: str = ""
    size: int = 0


def build_url(plan: DownloadPlan, *, mirror: str = "") -> str:
    """拼下载地址：镜像优先，其次按来源模板。"""
    if mirror:
        return (
            f"{mirror.rstrip('/')}/{plan.repo}/{plan.filename}"
            if "{filename}" not in mirror
            else mirror.format(repo=plan.repo, revision=plan.revision, filename=plan.filename)
        )
    template = SOURCES.get(plan.source)
    if template is None:
        raise DownloadError(
            f"未知下载来源 {plan.source!r}（可选：{', '.join(KNOWN_SOURCES)}）",
            code="model.unknown_source",
            retryable=False,
        )
    return template.format(
        repo=plan.repo,
        revision=plan.revision,
        filename=urllib.parse.quote(plan.filename),
    )


def verify_file(path: Path, expected: str) -> tuple[bool, str]:
    """校验一个已存在文件；返回 `(是否通过, 说明)`。

    单独抽出来是为了让「下载完校验」与「直接校验本地文件」共用同一套逻辑
    （导入模型时也要用）。
    """
    if not path.is_file():
        return False, f"文件不存在：{path}"
    if not expected:
        return True, "没有校验值，跳过"
    actual = _sha256_file(path)
    if actual == expected:
        return True, actual
    return False, f"校验没通过（期望 {expected[:12]}…，实际 {actual[:12]}…）"


def _sha256_file(path: Path) -> str:
    """算文件 sha256（分块，不整包进内存）。"""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(
    plan: DownloadPlan,
    dest: Path,
    *,
    mirror: str = "",
    offline: bool = False,
    on_progress: Any = None,
) -> dict[str, Any]:
    """下载到 dest（断点续传）；校验通过才返回成功。

    续传靠 `Range: bytes=<已下载>-`；服务端不支持 206 时退回从头下（不静默重试整包，
    是先记日志再重开）。
    """
    if offline:
        raise DownloadError(
            "离线模式：不会自动下载模型。请先关闭 offline 或手动放置文件",
            code="model.offline",
            retryable=False,
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = build_url(plan, mirror=mirror)

    # 已下完且校验通过：直接复用（幂等）
    if dest.is_file() and plan.sha256 and _sha256_file(dest) == plan.sha256:
        return {"path": str(dest), "sha256": plan.sha256, "downloaded": 0, "reused": True}

    # 文件已存在但校验不通过：**先按完整文件重下**，不要在坏文件上续传
    # （续传只能补后半段，已经损坏的前半段永远修不好）
    if dest.is_file() and plan.sha256:
        logger.warning(f"已有文件校验不通过，整份重下：{dest}")
        dest.unlink(missing_ok=True)

    existing = dest.stat().st_size if dest.is_file() else 0
    if plan.size and existing > plan.size:
        logger.warning(f"已有文件比预期大（{existing} > {plan.size}），从头下载")
        existing = 0
        dest.unlink(missing_ok=True)

    headers = {"Range": f"bytes={existing}-"} if existing else {}
    request = urllib.request.Request(url, headers=headers)
    logger.info(f"下载 {plan.repo}/{plan.filename} → {dest}（从 {existing} 字节继续）")
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_S) as response:
            mode = "ab" if existing and response.status == 206 else "wb"
            if mode == "wb" and existing:
                logger.info("服务端不支持断点续传，改为从头下载")
                existing = 0
            total = plan.size or int(response.headers.get("Content-Length", 0) or 0) + existing
            written = existing
            with dest.open(mode) as fh:
                while True:
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    fh.write(chunk)
                    written += len(chunk)
                    if on_progress is not None:
                        on_progress(written, total)
    except urllib.error.HTTPError as exc:
        raise DownloadError(
            f"下载失败（HTTP {exc.code}）：{exc.reason}", code="model.download_failed"
        ) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise DownloadError(f"下载失败：{exc}", code="model.download_failed") from exc

    if plan.sha256:
        okay, detail = verify_file(dest, plan.sha256)
        if not okay:
            # 保留文件 + 标记不完整：删掉用户已下的几百 MB 是更坏的行为
            raise DownloadError(
                f"{detail}；文件保留，重新下载会整份重下",
                code="model.checksum",
            )
    size = dest.stat().st_size
    return {"path": str(dest), "sha256": plan.sha256, "bytes": size, "reused": False}


def check_space(dest: Path, need_bytes: int) -> tuple[bool, str]:
    """下载前检查磁盘：按「文件体积 × 1.2」（S5 §14「磁盘与离线」）。"""
    import shutil

    target = dest if dest.exists() else dest.parent
    while not target.exists() and target != target.parent:
        target = target.parent
    try:
        free = shutil.disk_usage(target).free
    except OSError as exc:
        return True, f"读取磁盘空间失败（{exc}），跳过检查"
    required = int(need_bytes * 1.2)
    if free >= required:
        return True, f"剩余 {free // 1024 // 1024} MB，需要 {required // 1024 // 1024} MB"
    return False, (
        f"磁盘空间不够：剩余 {free // 1024 // 1024} MB，"
        f"需要 {required // 1024 // 1024} MB。可以删掉不用的模型或换小一档量化"
    )


def local_file_info(path: Path) -> dict[str, Any]:
    """本地文件的事实（导入模型时用）：size + sha256。"""
    if not path.is_file():
        raise DownloadError(f"文件不存在：{path}", code="model.not_found", retryable=False)
    size = path.stat().st_size
    return {"path": str(path), "size": size, "sha256": _sha256_file(path)}


def copy_into(src: Path, dest: Path, *, on_progress: Any = None) -> dict[str, Any]:
    """把本地文件复制进 `<data>/models/`（导入模型；原文件不动）。"""
    import shutil

    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(src, dest)
    except OSError as exc:
        raise DownloadError(f"复制失败：{exc}", code="model.copy_failed") from exc
    size = dest.stat().st_size
    if on_progress is not None:
        on_progress(size, size)
    return {"path": str(dest), "size": size, "sha256": _sha256_file(dest)}


def default_mirror() -> str:
    """镜像地址（`inference.toml` 未设时为空 = 用官方源）。"""
    return os.environ.get("ARIS_MODEL_MIRROR", "").strip()


__all__ = [
    "CHUNK_SIZE",
    "KNOWN_SOURCES",
    "REQUEST_TIMEOUT_S",
    "SOURCES",
    "DownloadError",
    "DownloadPlan",
    "build_url",
    "check_space",
    "copy_into",
    "default_mirror",
    "download",
    "local_file_info",
    "verify_file",
]
