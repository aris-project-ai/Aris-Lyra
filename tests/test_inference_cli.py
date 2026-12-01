"""S5b：inference 的 CLI 面（status / hardware / runtime / models）。

CLI 是「后端」：WebUI 有的能力必须先在 CLI 存在（AGENTS §2），故这里覆盖命令
本身的输出与错误处理，不重复测底层（底层在各自文件里）。

`main()` 会按环境探测语言；测试里统一固定 zh-CN，避免 CI 上 LANG 把断言切成英文。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aris.cli import main
from aris.i18n import set_locale


@pytest.fixture(autouse=True)
def _zh_cn(monkeypatch: pytest.MonkeyPatch) -> None:
    """`main()` 自己会 `set_locale()` 探测语言；固定 ARIS_LANGUAGE 才稳。"""
    monkeypatch.setenv("ARIS_LANGUAGE", "zh-CN")
    set_locale("zh-CN")


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = main(list(argv))
    return code, capsys.readouterr().out


def test_status_prints_facts(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    import os

    os.environ["ARIS_DATA_DIR"] = str(tmp_path)
    try:
        code, out = _run(capsys, "inference", "status")
    finally:
        os.environ.pop("ARIS_DATA_DIR", None)
    assert code == 0
    assert "本地推理" in out
    assert "CPU" in out


def test_status_json_is_parsable(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    import os

    os.environ["ARIS_DATA_DIR"] = str(tmp_path)
    try:
        code, out = _run(capsys, "inference", "status", "--json")
    finally:
        os.environ.pop("ARIS_DATA_DIR", None)
    assert code == 0
    # 输出里可能夹着日志行，取第一行以 `{` 开头的那段
    start = out.find("{")
    assert start >= 0, out
    payload = json.loads(out[start:])
    assert set(payload) >= {"runtime", "models", "cpu"}


def test_hardware_never_fails_without_gpu(capsys: pytest.CaptureFixture[str]) -> None:
    """无 GPU 是正常态，不能报错退出。"""
    code, out = _run(capsys, "inference", "hardware")
    assert code == 0
    assert "GPU" in out


def test_runtime_list_empty_message(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    import os

    os.environ["ARIS_DATA_DIR"] = str(tmp_path)
    try:
        code, out = _run(capsys, "inference", "runtime", "list")
    finally:
        os.environ.pop("ARIS_DATA_DIR", None)
    assert code == 0
    assert "运行时" in out


def test_runtime_install_rejects_unknown_backend(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    import os

    os.environ["ARIS_DATA_DIR"] = str(tmp_path)
    try:
        code, out = _run(capsys, "inference", "runtime", "install", "nope")
    finally:
        os.environ.pop("ARIS_DATA_DIR", None)
    assert code == 1
    assert "未知推理后端" in out


def test_models_list_empty(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    import os

    os.environ["ARIS_DATA_DIR"] = str(tmp_path)
    try:
        code, out = _run(capsys, "inference", "models", "list")
    finally:
        os.environ.pop("ARIS_DATA_DIR", None)
    assert code == 0
    assert "模型" in out


def test_models_recommended_lists_granite(capsys: pytest.CaptureFixture[str]) -> None:
    code, out = _run(capsys, "inference", "models", "recommended")
    assert code == 0
    assert "granite-embedding-97m-multilingual-r2" in out


def test_models_remove_missing_is_error(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    import os

    os.environ["ARIS_DATA_DIR"] = str(tmp_path)
    try:
        code, out = _run(capsys, "inference", "models", "remove", "nope")
    finally:
        os.environ.pop("ARIS_DATA_DIR", None)
    assert code == 1
    assert "nope" in out


def test_disabled_module_reports_clearly(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """模块关掉时 `status` 给可操作提示，不报服务缺失。"""
    monkeypatch.setattr("aris.infra.modules.module_enabled", lambda name: False)
    code, out = _run(capsys, "inference", "status")
    assert code == 1
    assert "inference" in out


def test_unknown_subcommand_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    """argparse 自己管非法子命令：退出码 2，不吞掉。"""
    with pytest.raises(SystemExit) as excinfo:
        _run(capsys, "inference", "bogus")
    assert excinfo.value.code == 2
