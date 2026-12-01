"""S5b T9：页面数据接口（只给数据模型，不做页面）。

页面布局由开发者设计，本模块只保证「字段名与状态取值稳定」（S5 §11）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aris.inference import page
from aris.inference.catalog import models


def _write_model(root: Path, model_id: str, *, with_files: bool = True) -> None:
    """造一个本地模型（可选：文件也造出来）。"""
    artifact = models.Artifact(
        id="onnx-fp32",
        format="onnx",
        quantization="fp32",
        files=(models.ModelFile(path="onnx/model.onnx", size=1024),),
    )
    models.write_entry(
        models.ModelEntry(
            id=model_id,
            display_name="演示模型",
            capabilities=("embedding",),
            artifacts=[artifact],
            current_artifact="onnx-fp32",
        ),
        root=root,
    )
    if with_files:
        target = models.path_for(model_id, root=root).artifact_dir("onnx-fp32")
        target.mkdir(parents=True, exist_ok=True)
        (target / "placeholder.bin").write_bytes(b"x")


@pytest.fixture
def isolated_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """把 catalog 的根指到临时目录（`models_root` 是唯一入口）。"""
    monkeypatch.setattr(models, "models_root", lambda: tmp_path)
    return tmp_path


def test_state_not_downloaded_when_no_files(isolated_catalog: Path) -> None:
    _write_model(isolated_catalog, "demo", with_files=False)
    cards = page.models_overview()
    assert len(cards) == 1
    assert cards[0]["state"] == page.STATE_NOT_DOWNLOADED
    assert cards[0]["artifacts"][0]["downloaded"] is False


def test_state_downloaded_when_files_present(isolated_catalog: Path) -> None:
    _write_model(isolated_catalog, "demo")
    cards = page.models_overview()
    assert cards[0]["state"] == page.STATE_DOWNLOADED
    assert cards[0]["artifacts"][0]["downloaded"] is True
    assert cards[0]["artifacts"][0]["current"] is True


def test_card_shape_is_stable(isolated_catalog: Path) -> None:
    """卡片字段是页面契约，不能随手改名。"""
    _write_model(isolated_catalog, "demo")
    card = page.models_overview()[0]
    assert set(card) == {
        "id",
        "name",
        "kind",
        "capabilities",
        "license",
        "verified",
        "notes",
        "state",
        "artifacts",
        "current_artifact",
        "backend",
        "vram_mb",
        "forced",
        "idle_s",
    }
    assert set(card["artifacts"][0]) == {
        "id",
        "format",
        "quantization",
        "bytes",
        "downloaded",
        "current",
        "backends",
        "min_vram_mb",
    }


def test_state_reflects_scheduler(isolated_catalog: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """在内存 / 忙碌 / 失败要能从卡片上看出来。"""
    _write_model(isolated_catalog, "demo")

    class FakeScheduler:
        def __init__(self, state: str) -> None:
            self._state = state

        def status(self):
            return [
                {
                    "model": "demo",
                    "state": self._state,
                    "vram_mb": 123,
                    "forced": True,
                    "idle_s": 4.0,
                }
            ]

    from aris.inference import scheduler as scheduler_module

    for state, expected in (
        ("ready", page.STATE_READY),
        ("busy", page.STATE_BUSY),
        ("failed", page.STATE_FAILED),
        ("unloading", page.STATE_UNLOADING),
    ):
        monkeypatch.setattr(scheduler_module, "scheduler", lambda s=state: FakeScheduler(s))
        card = page.models_overview()[0]
        assert card["state"] == expected
        assert card["vram_mb"] == 123
        assert card["forced"] is True


def test_overview_is_json_safe() -> None:
    payload = page.overview()
    json.dumps(payload, ensure_ascii=False)
    assert set(payload) == {
        "models",
        "runtimes",
        "runtime_root",
        "recommended",
        "hardware",
        "scheduler",
    }


def test_overview_survives_broken_scheduler(monkeypatch: pytest.MonkeyPatch) -> None:
    """页面接口不能因为调度器没起来就 500（AGENTS §4.1 同一条教训）。"""
    from aris.inference import scheduler as scheduler_module

    def boom():
        raise RuntimeError("调度器炸了")

    monkeypatch.setattr(scheduler_module, "scheduler", boom)
    payload = page.overview()
    assert payload["scheduler"]["models"] == []
    assert isinstance(payload["models"], list)


def test_recommended_listed(isolated_catalog: Path) -> None:
    payload = page.overview()
    ids = [item["model_id"] for item in payload["recommended"]]
    assert "granite-embedding-97m-multilingual-r2" in ids
