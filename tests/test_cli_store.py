"""`aris store info|embed`：只依赖总线契约取向量，不碰已退役的本地 provider。

背景：S5b 退役 Bekko 后这两个子命令还在读 `StoreConfig` 里早已删掉的字段，
`aris store info` 一跑就 AttributeError，而当时没有任何用例覆盖它。
"""

from __future__ import annotations

import argparse
import io
import sys

import pytest

from aris.cli.commands.store import _cmd_store
from aris.core import bus
from aris.infra.modules import module_enabled


def _ns(**kwargs) -> argparse.Namespace:
    return argparse.Namespace(**kwargs)


@pytest.fixture
def fake_embedding(monkeypatch: pytest.MonkeyPatch):
    """用假服务顶替真实 embedding：验证命令只认总线契约，不依赖本机装没装模型。"""
    calls: list[list[str]] = []

    def _embed(texts: list[str]) -> list[list[float]]:
        calls.append(list(texts))
        return [[0.1, -0.2, 0.3] for _ in texts]

    monkeypatch.setitem(
        bus._services, "inference.embed.identity", lambda: {"model": "fake-model", "dimension": 3}
    )
    monkeypatch.setitem(
        bus._services, "store.embed_status", lambda: {"status": "idle", "detail": "未预热"}
    )
    monkeypatch.setitem(bus._services, "store.embed", _embed)
    return calls


def test_store_info_reports_model_and_self_check(fake_embedding, capsys) -> None:
    assert _cmd_store(_ns(store_command="info", text=[])) == 0
    out = capsys.readouterr().out
    assert "model: fake-model | dimension: 3 | 状态: 未预热" in out
    assert "自检: 通过（返回 3 维向量）" in out
    assert len(fake_embedding) == 1, "info 只做一次自检编码"


def test_store_info_without_inference_is_a_readable_error(monkeypatch, capsys) -> None:
    """inference 没装配时 `call` 返回 None：要给一句人话，不能是 traceback。"""
    monkeypatch.setitem(bus._services, "inference.embed.identity", lambda: None)
    assert _cmd_store(_ns(store_command="info", text=[])) == 1
    assert "inference 模块已关闭" in capsys.readouterr().out


def test_store_embed_prints_one_row_per_text(fake_embedding, capsys) -> None:
    assert _cmd_store(_ns(store_command="embed", text=["你好", "world"])) == 0
    out = capsys.readouterr().out
    assert "3 维 | +0.1000, -0.2000, +0.3000 ... | 你好" in out
    assert "| world" in out
    assert fake_embedding == [["你好", "world"]]


def test_store_embed_without_text_fails(fake_embedding, monkeypatch, capsys) -> None:
    # pytest 默认接管 stdin，直接 read 会抛 OSError；这里给一个空的非终端 stdin
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert _cmd_store(_ns(store_command="embed", text=[])) == 1
    assert "没有可编码的文本" in capsys.readouterr().out
    assert fake_embedding == []


def test_store_embed_reads_lines_from_stdin(fake_embedding, monkeypatch, capsys) -> None:
    """管道喂入：逐行编码，空行跳过。"""
    monkeypatch.setattr(sys, "stdin", io.StringIO("第一行\n\n  \nsecond\n"))
    assert _cmd_store(_ns(store_command="embed", text=[])) == 0
    out = capsys.readouterr().out
    assert fake_embedding == [["第一行", "second"]]
    assert out.count("3 维 |") == 2


def test_store_embed_reports_backend_error(fake_embedding, monkeypatch, capsys) -> None:
    def _broken(texts: list[str]) -> list[list[float]]:
        raise RuntimeError("没有可用的 embedding 模型：先跑 `aris inference models add`")

    monkeypatch.setitem(bus._services, "store.embed", _broken)
    assert _cmd_store(_ns(store_command="embed", text=["x"])) == 1
    assert "没有可用的 embedding 模型" in capsys.readouterr().out


@pytest.mark.skipif(
    not module_enabled("store") or not module_enabled("inference"),
    reason="store / inference 模块已关闭",
)
def test_store_info_runs_against_real_services(capsys) -> None:
    """不替身、不装模型也要能跑完：identity 不加载模型，真正的编码失败只报一句人话。

    这条守的是「命令本身不崩」——装配缺服务、字段改名之类的回归会在这里以
    traceback 的形式冒出来，而不是等到用户手敲 `aris store info`。
    """
    _cmd_store(_ns(store_command="info", text=[]))
    out = capsys.readouterr().out
    assert "model:" in out
    assert "Traceback" not in out
