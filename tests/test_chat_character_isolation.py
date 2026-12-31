"""S10 T19：chat 的多角色隔离（管线与会话实例）。

每 cid 一条管线、一份会话实例：不同 cid 可以并行，同一 cid 严格串行。
"""

from __future__ import annotations

import threading
import time

from aris.chat import submit as submit_mod
from aris.chat.queue import InboundPipeline
from aris.core.inbound import InboundMessage


def _message(cid: str, text: str) -> InboundMessage:
    return InboundMessage(
        cid=cid,
        platform="tui",
        account_id="local",
        chat_id="room",
        chat_type="frontend",
        chat_label="",
        sender_id="user",
        sender_label="",
        event_id=text,
        text=text,
    )


def test_pipelines_parallel_across_cids_serial_within_cid() -> None:
    """两条管线互不阻塞；同一 cid 的第二批必须等第一批跑完。"""
    from aris.chat.conf import get_chat_config

    config = get_chat_config()
    release = threading.Event()
    started = {"c1": threading.Event(), "c2": threading.Event()}
    all_done = threading.Event()
    lock = threading.Lock()
    order: list[str] = []
    active = {"c1": 0, "c2": 0}
    max_active = {"c1": 0, "c2": 0}

    def executor(batch: object) -> None:
        cid = batch.cid  # type: ignore[attr-defined]
        with lock:
            active[cid] += 1
            max_active[cid] = max(max_active[cid], active[cid])
            started[cid].set()
        release.wait(5)
        with lock:
            order.append(cid + ":" + batch.messages[0].text)  # type: ignore[attr-defined]
            active[cid] -= 1
            if len(order) == 3:
                all_done.set()

    p1 = InboundPipeline(
        "c1", config=config, batch_executor=executor, control_executor=lambda item: None
    )
    p2 = InboundPipeline(
        "c2", config=config, batch_executor=executor, control_executor=lambda item: None
    )
    p1.submit(_message("c1", "a"))
    p2.submit(_message("c2", "b"))
    assert started["c1"].wait(2) and started["c2"].wait(2), "不同 cid 应能同时执行"

    p1.submit(_message("c1", "c"))
    time.sleep(0.1)
    with lock:
        assert max_active["c1"] == 1, "同一 cid 不应并行"

    release.set()
    assert all_done.wait(5), f"三条批次应全部完成，实际 {order}"
    with lock:
        assert [item for item in order if item.startswith("c1:")] == ["c1:a", "c1:c"]
        assert [item for item in order if item.startswith("c2:")] == ["c2:b"]
        assert max_active["c1"] == 1
        assert max_active["c2"] == 1


def test_session_instances_are_per_cid(monkeypatch) -> None:
    """submit 的会话表按 cid 懒建，不同角色不共享 ChatSession。"""
    import aris.chat.session as session_mod

    class FakeSession:
        def __init__(self, cid: str) -> None:
            self.cid = cid

    monkeypatch.setattr(session_mod, "ChatSession", FakeSession)
    monkeypatch.setattr(submit_mod, "ChatSession", FakeSession)
    submit_mod._sessions.clear()
    try:
        first = submit_mod._session_for("c1")
        assert submit_mod._session_for("c1") is first
        assert submit_mod._session_for("c2") is not first
    finally:
        submit_mod._sessions.clear()
