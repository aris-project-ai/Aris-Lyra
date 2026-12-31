"""GPU / 磁盘探测：**只作闸门，不落盘**（S5 §3「校验与探测」）。

为什么结果不写进配置：换卡、换驱动、插拔外接卡都会让落盘的探测结果变成过期事实，
而过期事实比没有事实更坏——它会让人以为「明明能跑却不给装」。
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

# 探测命令超时（秒）：GPU 工具在驱动异常时会挂住，不能无限等
PROBE_TIMEOUT_S = 5.0


@dataclass(frozen=True, slots=True)
class GpuInfo:
    """探测到的 GPU 事实（全部为 None/0 表示没有可用的加速设备）。"""

    kind: str | None = None  # cuda / rocm / vulkan
    name: str = ""
    total_mb: int = 0
    free_mb: int = 0
    detail: str = ""

    @property
    def available(self) -> bool:
        """是否有可用的加速设备。"""
        return self.kind is not None

    def as_dict(self) -> dict[str, object]:
        """JSON 安全视图。"""
        return {
            "available": self.available,
            "kind": self.kind or "",
            "name": self.name,
            "total_mb": self.total_mb,
            "free_mb": self.free_mb,
            "detail": self.detail,
        }


def _run(cmd: list[str]) -> str | None:
    """跑一条探测命令；命令不存在 / 失败 / 超时一律返回 None（探测失败不是错误）。"""
    if shutil.which(cmd[0]) is None:
        return None
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=PROBE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug(f"探测命令失败 {cmd[0]}：{exc}")
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def probe_nvidia() -> GpuInfo | None:
    """`nvidia-smi` 探测 CUDA：取显存总量 / 剩余与卡名。"""
    out = _run(
        ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"]
    )
    if not out:
        return None
    line = out.strip().splitlines()[0] if out.strip() else ""
    parts = [part.strip() for part in line.split(",")]
    if len(parts) < 3:
        return None
    try:
        total = int(float(parts[1]))
        free = int(float(parts[2]))
    except ValueError:
        return None
    return GpuInfo(kind="cuda", name=parts[0], total_mb=total, free_mb=free, detail="nvidia-smi")


def probe_rocm() -> GpuInfo | None:
    """`rocm-smi` 探测 ROCm：只取卡名，显存从 sysfs 读（rocm-smi 输出格式不稳）。"""
    out = _run(["rocm-smi", "--showproductname"])
    if not out:
        return None
    name = ""
    for line in out.splitlines():
        if "Card series" in line or "Card SKU" in line:
            name = line.split(":", 1)[-1].strip()
            break
    total, free = _read_amdgpu_vram()
    return GpuInfo(kind="rocm", name=name, total_mb=total, free_mb=free, detail="rocm-smi")


def _read_amdgpu_vram() -> tuple[int, int]:
    """从 `/sys/class/drm/card*/device/mem_info_vram_*` 读显存（MB）。"""
    root = Path("/sys/class/drm")
    if not root.is_dir():
        return 0, 0
    total = 0
    used = 0
    for card in sorted(root.glob("card*/device")):
        total_file = card / "mem_info_vram_total"
        used_file = card / "mem_info_vram_used"
        try:
            if total_file.is_file():
                total = max(total, int(total_file.read_text().strip()) // (1024 * 1024))
            if used_file.is_file():
                used = max(used, int(used_file.read_text().strip()) // (1024 * 1024))
        except OSError, ValueError:
            continue
    return total, max(total - used, 0)


def probe_vulkan() -> GpuInfo | None:
    """`vulkaninfo --summary` 探测 Vulkan（AMD / Intel 核显也常走这条）。"""
    out = _run(["vulkaninfo", "--summary"])
    if not out or "deviceName" not in out:
        return None
    name = ""
    for line in out.splitlines():
        if "deviceName" in line:
            name = line.split("=", 1)[-1].strip()
            break
    return GpuInfo(kind="vulkan", name=name, detail="vulkaninfo")


def detect_gpu() -> GpuInfo:
    """按 CUDA → ROCm → Vulkan 顺序探测；都没有则返回空 GpuInfo（纯 CPU）。

    探测结果**不进配置**：每次用到时重新探（换卡 / 换驱动后立刻生效）。
    """
    for probe in (probe_nvidia, probe_rocm, probe_vulkan):
        info = probe()
        if info is not None:
            return info
    return GpuInfo(detail="未探测到 CUDA / ROCm / Vulkan")


def variant_available(variant: str, gpu: GpuInfo | None = None) -> tuple[bool, str]:
    """某个变体在当前机器上是否可装（闸门）。

    返回 `(可装, 说明)`；不可装时的说明要能直接展示给用户（含可行变体建议）。

    **闸门只管「包能不能装、能不能跑」**，不管「跑得好不好」：
    ONNX 的 `openvino` 变体在纯 CPU 上也能装（OpenVINO EP 会退回 CPU 执行），
    只是没有加速收益——这属于「能跑」，不拦。
    """
    info = gpu if gpu is not None else detect_gpu()
    if variant == "cpu":
        return True, "CPU 变体，任何机器都可装"
    if variant == "openvino":
        return True, "OpenVINO 变体；没有 Intel GPU / NPU 时会退回 CPU 执行，只是没有加速"
    if variant == "directml":
        return False, "DirectML 只有 Windows wheel，Linux 上装不到；请改用 cpu 或 cuda 变体"
    if variant in ("cu124", "cuda"):
        if info.kind == "cuda":
            return True, f"检测到 CUDA 设备：{info.name}"
        return False, "未检测到 CUDA 设备；请改用 cpu 变体，或先安装 NVIDIA 驱动"
    if variant == "rocm72":
        if info.kind == "rocm":
            return True, f"检测到 ROCm 设备：{info.name}"
        return False, "未检测到 ROCm 设备；请改用 cpu 变体，或先安装 ROCm 驱动"
    if variant == "vulkan":
        if info.kind == "vulkan":
            return True, f"检测到 Vulkan 设备：{info.name}"
        return False, "未检测到 Vulkan 设备；请改用 cpu 变体"
    return False, f"未知变体 {variant!r}（可选：cpu / cu124 / rocm72 / vulkan）"


def free_disk_mb(path: Path) -> int:
    """某路径所在分区的剩余空间（MB）；路径不存在时向上找最近的已存在父目录。"""
    target = path.resolve()
    while not target.exists() and target != target.parent:
        target = target.parent
    try:
        usage = shutil.disk_usage(target)
    except OSError as exc:
        logger.warning(f"读取磁盘空间失败（{target}）：{exc}")
        return 0
    return usage.free // (1024 * 1024)


def check_disk(path: Path, need_mb: int) -> tuple[bool, str]:
    """装前检查磁盘：按「wheel 体积 × 2」（S5 §14「磁盘与离线」）。"""
    free = free_disk_mb(path)
    required = need_mb * 2
    if free >= required:
        return True, f"剩余 {free} MB，需要 {required} MB"
    return False, (
        f"磁盘空间不够：剩余 {free} MB，需要 {required} MB（安装体积 × 2）。"
        "可以清理不需要的运行时旧版本或模型后再试"
    )


__all__ = [
    "PROBE_TIMEOUT_S",
    "GpuInfo",
    "check_disk",
    "detect_gpu",
    "free_disk_mb",
    "probe_nvidia",
    "probe_rocm",
    "probe_vulkan",
    "variant_available",
]
