"""S10 T17：CLI 收口（aris memory … / aris character …）。

守两件事：

- 每个前端能力都有命令（解析器能认，含子命令与参数）；
- 命令函数真的能跑通（笔记走临时 <data>；角色走临时角色仓库）。
"""

from __future__ import annotations

import pytest

from aris.character import CharacterStore, carrier
from aris.cli.parser import build_parser
from aris.infra import paths


@pytest.fixture
def cli(data_env):
    parser, _ = build_parser()
    return parser


@pytest.fixture
def data_env(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    return tmp_path


def test_parser_accepts_memory_and_character_commands(cli) -> None:
    """命令面覆盖 MEMORY §15 与 S10 §4.8 的主要入口。"""
    samples = [
        ["memory", "list", "--library", "x", "--cid", "c1"],
        ["memory", "search", "预算", "--scope", "raw"],
        ["memory", "recall", "--limit", "2"],
        ["memory", "open", "e1"],
        ["memory", "timeline", "--cid", "c1", "--recompute"],
        ["memory", "set-weight", "e1", "512"],
        ["memory", "mark-important", "e1"],
        ["memory", "pin", "e1"],
        ["memory", "hide", "e1", "--visibility", "private"],
        ["memory", "purge", "e1", "-y"],
        ["memory", "migrate", "--library", "x"],
        ["memory", "entities", "list", "--with-card"],
        ["memory", "entities", "merge", "a", "b", "c"],
        ["memory", "entities", "rename", "a", "新名"],
        ["memory", "facts", "list", "--entity", "a"],
        ["memory", "facts", "edit", "f1", "--confidence", "0.5"],
        ["memory", "facts", "remove", "f1"],
        ["memory", "impression", "show", "老张"],
        ["memory", "impression", "set", "老张", "新印象"],
        ["memory", "impression", "clear", "老张"],
        ["memory", "owner", "show"],
        ["memory", "owner", "set", "老张"],
        ["memory", "owner", "clear"],
        ["memory", "importance", "show", "老张"],
        ["memory", "importance", "set", "老张", "80"],
        ["memory", "pin-person", "set", "老张"],
        ["memory", "pin-person", "clear", "老张"],
        ["memory", "notes", "list"],
        ["memory", "notes", "search", "预算"],
        ["memory", "notes", "show", "n1"],
        ["memory", "notes", "edit", "--content", "标题\n正文"],
        ["memory", "notes", "remove", "n1"],
        ["memory", "library", "create", "--name", "新库", "--backend", "memory-lite"],
        ["memory", "library", "list"],
        ["memory", "snapshot", "--library", "x"],
        ["memory", "snapshots", "--library", "x"],
        ["memory", "snapshot-restore", "--library", "x", "pkg"],
        ["character", "new", "--name", "Aris", "--cid", "aaa"],
        ["character", "list"],
        ["character", "show", "aaa"],
        ["character", "rename", "aaa", "新名"],
        ["character", "set-prompt", "aaa", "--text", "人设"],
        ["character", "model", "aaa", "p/m"],
        ["character", "library", "aaa"],
        ["character", "delete", "aaa", "-y"],
        ["character", "trash"],
        ["character", "restore", "aaa-20261223-000000"],
        ["character", "purge", "aaa-20261223-000000", "-y"],
    ]
    for argv in samples:
        args = cli.parse_args(argv)
        assert hasattr(args, "func"), argv


def test_notes_cli_roundtrip(cli, data_env, capsys) -> None:
    """笔记命令真的落库、能查能删(每角色独立 SQLite)。"""
    args = cli.parse_args(["memory", "notes", "edit", "--cid", "c1", "--content", "标题\n正文"])
    assert args.func(args) == 0
    note_id = capsys.readouterr().out.strip().splitlines()[-1]

    args = cli.parse_args(["memory", "notes", "search", "--cid", "c1", "正文"])
    assert args.func(args) == 0
    assert note_id in capsys.readouterr().out

    args = cli.parse_args(["memory", "notes", "remove", "--cid", "c1", note_id])
    assert args.func(args) == 0
    args = cli.parse_args(["memory", "notes", "show", "--cid", "c1", note_id])
    assert args.func(args) == 1


def test_character_cli_lifecycle(cli, data_env, monkeypatch, capsys) -> None:
    monkeypatch.setattr(carrier, "_store", CharacterStore(data_env / "characters"))
    args = cli.parse_args(["character", "new", "--name", "验收", "--cid", "aaa"])
    assert args.func(args) == 0
    args = cli.parse_args(["character", "list"])
    assert args.func(args) == 0
    assert "aaa" in capsys.readouterr().out
    args = cli.parse_args(["character", "show", "aaa"])
    assert args.func(args) == 0
    shown = capsys.readouterr().out
    assert "验收" in shown
    assert "人设为空" in shown or "(empty persona)" in shown


def test_character_purge_subcommand_is_parsed(cli) -> None:
    """回收站彻底删除：子命令名不能被父级默认值覆盖。"""
    args = cli.parse_args(["character", "purge", "some-trash-name", "-y"])
    assert args.character_command == "purge"
