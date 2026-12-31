"""段头格式（§4.4 2026-11-13 定）：群 / 私 / 前端三种形态。"""

from __future__ import annotations

import pytest

from aris.chat.session import format_source_header


@pytest.mark.parametrize(
    ("platform", "chat_label", "chat_type", "sender_label", "want"),
    [
        # 群聊：有 | 表示群里谁在说
        ("Matrix", "摸鱼群", "group", "小明", "[Matrix 摸鱼群 | 小明] "),
        # 私聊：不带 |
        ("Matrix", "小明", "private", "小明", "[Matrix 小明] "),
        # 群聊无名称：退化只写说话者（不重复群名）
        ("Matrix", "", "group", "小明", "[Matrix 小明] "),
        # 前端：不写说话者（座前可能是普通用户）
        ("TUI", "", "frontend", "", "[TUI] "),
        ("WebUI", "", "frontend", "", "[WebUI] "),
        # 别名已带平台短名时不重复（微信·小明 → [微信 小明]）
        ("微信", "微信·小明", "private", "", "[微信 小明] "),
    ],
)
def test_header_shapes(
    platform: str, chat_label: str, chat_type: str, sender_label: str, want: str
) -> None:
    got = format_source_header(
        platform=platform, chat_label=chat_label, chat_type=chat_type, sender_label=sender_label
    )
    assert got == want


def test_header_has_no_internal_ids() -> None:
    """段头不含平台内部 id（随机串破坏提示稳定性、吃不到 KV cache）。"""
    got = format_source_header(
        platform="Matrix", chat_label="摸鱼群", chat_type="group", sender_label="小明"
    )
    assert "!" not in got and "@" not in got and ":" not in got
