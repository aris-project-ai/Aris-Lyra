"""S5b T2：运行时供给（目录布局 / 蓝绿切换 / 校验 / GPU 闸门 / 磁盘）。

真装 venv 的用例标 `@pytest.mark.slow` 并在无网络时跳过；本机验证用
`ARIS_INFERENCE_INSTALL=1` 触发真装（默认不装，避免 CI 拉 GB 级 wheel）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from aris.inference.runtime import detect, install, layout

# ---------------------------------------------------------------------------
# 目录布局
# ---------------------------------------------------------------------------


def test_path_layout(tmp_path: Path) -> None:
    target = layout.path_for("llama_cpp", "cpu", "1.2.3", root=tmp_path)
    assert target.base == tmp_path / "llama_cpp" / "cpu"
    assert target.dir == tmp_path / "llama_cpp" / "cpu" / "1.2.3"
    assert target.venv == target.dir / "venv"
    assert target.python == target.venv / "bin" / "python"
    assert target.manifest == target.dir / "runtime.json"
    assert target.current == target.base / "current"


def test_current_version_none_when_missing(tmp_path: Path) -> None:
    assert layout.current_version("llama_cpp", "cpu", root=tmp_path) is None


def test_switch_current_is_atomic_and_reports_previous(tmp_path: Path) -> None:
    first = layout.path_for("llama_cpp", "cpu", "1.0.0", root=tmp_path)
    second = layout.path_for("llama_cpp", "cpu", "2.0.0", root=tmp_path)
    first.dir.mkdir(parents=True)
    second.dir.mkdir(parents=True)
    assert layout.switch_current(first) is None
    assert layout.current_version("llama_cpp", "cpu", root=tmp_path) == "1.0.0"
    previous = layout.switch_current(second)
    assert layout.current_version("llama_cpp", "cpu", root=tmp_path) == "2.0.0"
    assert previous == first.dir.resolve()


def test_switch_current_keeps_previous_by_default(tmp_path: Path) -> None:
    """蓝绿：旧版本默认保留一轮，新版本出问题能切回去。"""
    first = layout.path_for("llama_cpp", "cpu", "1.0.0", root=tmp_path)
    second = layout.path_for("llama_cpp", "cpu", "2.0.0", root=tmp_path)
    first.dir.mkdir(parents=True)
    second.dir.mkdir(parents=True)
    layout.switch_current(first)
    layout.switch_current(second)
    assert first.dir.is_dir()


def test_list_installed_marks_current_and_broken(tmp_path: Path) -> None:
    good = layout.path_for("onnx_runtime", "cpu", "1.0.0", root=tmp_path)
    (good.venv / "bin").mkdir(parents=True)
    good.python.write_text("#!/bin/sh\n", encoding="utf-8")
    good.python.chmod(0o755)
    bad = layout.path_for("onnx_runtime", "cpu", "2.0.0", root=tmp_path)
    (bad.venv / "bin").mkdir(parents=True)
    bad.python.write_text("#!/bin/sh\n", encoding="utf-8")
    bad.python.chmod(0o644)  # 不可执行 = 损坏

    layout.write_manifest(
        good,
        layout.RuntimeManifest(
            backend="onnx_runtime", variant="cpu", version="1.0.0", python="3.13", packages=["x"]
        ),
    )
    layout.switch_current(good)

    items = layout.list_installed(root=tmp_path)
    assert len(items) == 2
    by_version = {item["version"]: item for item in items}
    assert by_version["1.0.0"]["current"] is True
    assert by_version["2.0.0"]["current"] is False
    assert by_version["2.0.0"]["broken"] is True


def test_manifest_roundtrip(tmp_path: Path) -> None:
    target = layout.path_for("llama_cpp", "cpu", "1.0.0", root=tmp_path)
    manifest = layout.RuntimeManifest(
        backend="llama_cpp",
        variant="cpu",
        version="1.0.0",
        python="3.13",
        packages=["llama-cpp-python>=0.3,<0.4"],
        aris_version="0.6.0",
        installed_at="2026-12-01T00:00:00+00:00",
    )
    path = layout.write_manifest(target, manifest)
    assert path == target.manifest
    assert json.loads(path.read_text(encoding="utf-8"))["packages"] == [
        "llama-cpp-python>=0.3,<0.4"
    ]
    assert layout.read_manifest(target) == manifest.as_dict()


def test_read_manifest_returns_none_when_corrupt(tmp_path: Path) -> None:
    target = layout.path_for("llama_cpp", "cpu", "1.0.0", root=tmp_path)
    target.dir.mkdir(parents=True)
    target.manifest.write_text("not json", encoding="utf-8")
    assert layout.read_manifest(target) is None


# ---------------------------------------------------------------------------
# 探测与闸门
# ---------------------------------------------------------------------------


def test_cpu_variant_always_available() -> None:
    ok, why = detect.variant_available("cpu", detect.GpuInfo())
    assert ok is True
    assert "CPU" in why


def test_gpu_variant_rejected_without_device() -> None:
    ok, why = detect.variant_available("cu124", detect.GpuInfo())
    assert ok is False
    assert "cpu" in why  # 给可行变体建议


def test_gpu_variant_accepted_with_device() -> None:
    gpu = detect.GpuInfo(kind="cuda", name="RTX 4090", total_mb=24576, free_mb=20000)
    ok, why = detect.variant_available("cu124", gpu)
    assert ok is True
    assert "RTX 4090" in why


def test_unknown_variant_rejected() -> None:
    ok, why = detect.variant_available("tpu9000", detect.GpuInfo())
    assert ok is False
    assert "未知变体" in why


def test_detect_gpu_never_raises() -> None:
    """没 GPU 的机器上是正常态，不是错误。"""
    info = detect.detect_gpu()
    assert isinstance(info, detect.GpuInfo)
    assert info.as_dict()["available"] in (True, False)


def test_free_disk_falls_back_to_existing_parent(tmp_path: Path) -> None:
    assert detect.free_disk_mb(tmp_path / "not" / "yet" / "created") > 0


def test_check_disk_uses_double_size(tmp_path: Path) -> None:
    ok, _ = detect.check_disk(tmp_path, 1)
    assert ok is True
    huge, why = detect.check_disk(tmp_path, 10**9)
    assert huge is False
    assert "磁盘空间不够" in why


# ---------------------------------------------------------------------------
# 安装（默认不真装；ARIS_INFERENCE_INSTALL=1 时真装）
# ---------------------------------------------------------------------------


def test_install_rejects_gpu_variant_without_gpu(tmp_path: Path) -> None:
    from aris.inference.backends import spec_for

    with pytest.raises(layout.ProvisionError) as excinfo:
        install.install_backend(spec_for("llama_cpp"), variant="cu124", root=tmp_path)
    assert excinfo.value.code == "runtime.variant_unavailable"


def test_verify_rejects_missing_interpreter(tmp_path: Path) -> None:
    target = layout.path_for("onnx_runtime", "cpu", "1.0.0", root=tmp_path)
    ok, why = install.verify(target)
    assert ok is False
    assert "解释器不存在" in why


def test_backend_specs_are_declared() -> None:
    """v1 只支持两个后端；未知后端要报可读错误。"""
    from aris.inference.backends import known_backends, spec_for

    # 决策模型只能走 xllamacpp（llama-cpp-python 无 systemone 入口，T10 实测）
    assert set(known_backends()) == {"llama_cpp", "onnx_runtime", "xllamacpp"}
    spec = spec_for("onnx_runtime")
    assert spec.default_variant == "cpu"
    assert spec.variant("cpu").packages
    with pytest.raises(ValueError):
        spec_for("nope")


def test_onnx_variants_match_real_packages() -> None:
    """变体名必须对应真实存在的包（DirectML 只有 Windows wheel，Linux 装不到）。"""
    from aris.inference.backends import spec_for

    spec = spec_for("onnx_runtime")
    assert set(spec.variants) == {"cpu", "cuda", "openvino", "directml"}
    assert "onnxruntime>=" in spec.variant("cpu").packages[0]
    assert "onnxruntime-gpu" in spec.variant("cuda").packages[0]
    assert "onnxruntime-openvino" in spec.variant("openvino").packages[0]
    assert "onnxruntime-directml" in spec.variant("directml").packages[0]
    # 每个变体都必须带协议层依赖（漏了 worker 会在握手前 ModuleNotFoundError）
    for variant in spec.variants.values():
        assert any("msgpack" in pkg for pkg in variant.packages)


def test_llama_cpp_variants_use_distinct_indexes() -> None:
    from aris.inference.backends import spec_for

    spec = spec_for("llama_cpp")
    # **cpu 也要官方索引**：PyPI 上只有 sdist，从源码装需要 CMake 工具链（本机是坏的）
    assert spec.variant("cpu").index_url.endswith("/whl/cpu")
    assert "cu124" in spec.variant("cu124").index_url
    assert spec.variant("cu124").index_url != spec.variant("rocm72").index_url
    # wheel 实际托管在 GitHub Releases：必须带 github_wheel 才会走镜像预取
    for variant in spec.variants.values():
        assert variant.github_wheel
    assert "cpu" not in spec.variant("cuda" if "cuda" in spec.variants else "cu124").index_url


@pytest.mark.skipif(
    os.environ.get("ARIS_INFERENCE_INSTALL") != "1",
    reason="真装运行时较慢（需联网）；设 ARIS_INFERENCE_INSTALL=1 才跑",
)
def test_real_install_onnx_runtime(tmp_path: Path) -> None:
    """真装 onnx_runtime/cpu 并自检——T6 embedding 的前提。"""
    from aris.inference.backends import spec_for

    spec = spec_for("onnx_runtime")
    result = install.install_backend(spec, variant="cpu", root=tmp_path)
    assert result["created"] is True
    target = layout.path_for("onnx_runtime", "cpu", str(result["version"]), root=tmp_path)
    assert target.python.is_file()
    assert layout.current_version("onnx_runtime", "cpu", root=tmp_path) == result["version"]
    # 幂等：再装一次不重建
    again = install.install_backend(
        spec, variant="cpu", version=str(result["version"]), root=tmp_path
    )
    assert again["created"] is False


@pytest.mark.skipif(
    os.environ.get("ARIS_INFERENCE_INSTALL") != "1",
    reason="真装运行时较慢（需联网）；设 ARIS_INFERENCE_INSTALL=1 才跑",
)
def test_real_install_is_green_blue(tmp_path: Path) -> None:
    """蓝绿：新版本装进新目录，旧目录保留。"""
    from aris.inference.backends import spec_for

    spec = spec_for("onnx_runtime")
    first = install.install_backend(spec, variant="cpu", version="v1", root=tmp_path)
    second = install.install_backend(spec, variant="cpu", version="v2", root=tmp_path)
    assert first["created"] and second["created"]
    assert second["previous"] is not None
    assert Path(str(first["path"])).is_dir()
    assert layout.current_version("onnx_runtime", "cpu", root=tmp_path) == "v2"
