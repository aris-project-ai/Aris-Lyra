"""/# 三端分治：本体只放通用语法与通用控制动作，专属指令归各端。"""

from __future__ import annotations

from aris.chat.commands import parse_command
from aris.chat.tui_commands import TUI_EXTRA_COMMANDS, tui_command_help
from aris.platforms.commands import dispatch_platform_command, platform_command_help


def test_parse_command_is_shared_syntax_only() -> None:
    parsed = parse_command("  /#NEW-S  extra arg ")
    assert parsed is not None and parsed.name == "new-s" and parsed.arg == "extra arg"
    assert parse_command("hello") is None


def test_tui_owns_clear_quit_exit_and_interaction_hint() -> None:
    assert {"clear", "quit", "exit"} == TUI_EXTRA_COMMANDS
    help_text = tui_command_help()
    assert "/#clear" in help_text and "/#quit" in help_text and "/#exit" in help_text
    assert "Shift+Enter" in help_text


def test_platform_help_excludes_tui_only_commands_and_hints() -> None:
    help_text = platform_command_help()
    assert "/#help" in help_text and "/#new-s" in help_text
    assert "/#clear" not in help_text
    assert "/#quit" not in help_text and "/#exit" not in help_text
    assert "Shift+Enter" not in help_text
    assert dispatch_platform_command("cid1", "help") == help_text


def test_platform_unknown_command_falls_through_to_model() -> None:
    assert dispatch_platform_command("cid1", "clear") is None
