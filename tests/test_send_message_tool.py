"""T6：send_message 工具语义（护栏 / 别名解析 / quote / 自主性）。"""

import sys

sys.path.insert(0, "/home/kasamorin/Codes/Aris-Project/src")
import os

os.environ.setdefault("ARIS_DATA_DIR", "/tmp/aris-t6-test")

from aris.platforms.aliases import AliasBook
from aris.platforms.tools import SendGate, build_tool_spec


class FakeManager:
    def __init__(self):
        self.sent = []

    def send(self, target, text, **kw):
        self.sent.append((target, text, kw.get("reply_to")))
        return {"ok": True, "event_id": "$s1"}


def _setup():
    book = AliasBook()
    book.register(
        account="main",
        account_display="主",
        chat_id="!r1:x",
        chat_type="group",
        manual_name="摸鱼群",
    )
    book.register(
        account="main",
        account_display="主",
        chat_id="!r2:x",
        chat_type="private",
        manual_name="小明",
    )
    mgr = FakeManager()
    gate = SendGate()
    gate.reset(trigger_source="Matrix·摸鱼群")  # 本轮来源
    spec = build_tool_spec(
        manager=mgr,
        gate=gate,
        book=book,
        account_id="main",
        source_target="Matrix·摸鱼群",
        quote_event_id="$trigger1",
        cid="cid1",
    )
    return spec, mgr, gate, book


def test_send_to_source_no_target():
    spec, mgr, _gate, _ = _setup()
    r = spec.fn(text="你好")  # 省略 target → 本轮来源
    assert r.ok and r.content == "已发送至 Matrix·摸鱼群"
    assert mgr.sent[0][0] == "Matrix·摸鱼群"
    assert mgr.sent[0][1] == "你好"


def test_send_cross_target():
    spec, mgr, _, _ = _setup()
    r = spec.fn(target="Matrix·小明", text="私聊话")
    assert r.ok
    assert mgr.sent[0][0] == "Matrix·小明"


def test_quote_uses_trigger_event():
    spec, mgr, _, _ = _setup()
    r = spec.fn(text="引用回复", quote=True)
    assert r.ok and mgr.sent[0][2] == "$trigger1"  # 引用触发源


def test_quote_ignored_without_trigger():
    _spec, mgr, _, _ = _setup()
    gate2 = SendGate()
    gate2.reset(trigger_source=None)  # 无触发源
    spec2 = build_tool_spec(
        manager=mgr,
        gate=gate2,
        book=book2(),
        account_id="main",
        source_target=None,
        quote_event_id=None,
        cid="cid1",
    )
    spec2.fn(target="Matrix·摸鱼群", text="x", quote=True)
    assert mgr.sent[0][2] is None  # quote 忽略


def book2():
    book = AliasBook()
    book.register(
        account="main",
        account_display="主",
        chat_id="!r1:x",
        chat_type="group",
        manual_name="摸鱼群",
    )
    return book


def test_max_sends_per_turn():
    spec, mgr, gate, _ = _setup()
    for i in range(3):
        spec.fn(text=f"第{i}条", target=("Matrix·摸鱼群", "Matrix·小明", "Matrix·摸鱼群")[i])
        gate.last_sent_at = 0.0  # 清 1s 限流（只验条数护栏）
    r = spec.fn(text="第4条")
    assert not r.ok and "上限" in r.content
    assert len(mgr.sent) == 3


def test_unknown_alias_lists_candidates():
    spec, mgr, _, _ = _setup()
    r = spec.fn(target="Matrix·不存在的群", text="x")
    assert not r.ok
    assert "Matrix·摸鱼群" in r.content and "Matrix·小明" in r.content  # 候选列出
    assert len(mgr.sent) == 0


def test_same_target_rate_limit():
    spec, _mgr, _, _ = _setup()
    spec.fn(text="a")  # 摸鱼群
    r = spec.fn(text="b")  # 同目标 1s 内
    assert not r.ok and "过快" in r.content


def test_autonomy_within_whitelist():
    """硬原则：白名单内想给谁发就给谁发——不按发送者身份设闸。"""
    spec, _mgr, _, _ = _setup()
    r = spec.fn(target="Matrix·小明", text="主动打招呼")  # 本轮来源是摸鱼群，主动跨目标
    assert r.ok, r.content
