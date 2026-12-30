"""owner loop 跨线程调度：start_sync 必须唤醒 owner 线程的长轮询任务。"""

from __future__ import annotations

import asyncio
import threading

from aris.platforms.adapters.weixin_clawbot.adapter import WeixinClawbotAdapter
from aris.platforms.config import PlatformAccount


def test_start_sync_schedules_run_across_threads() -> None:
    ready = threading.Event()
    started = threading.Event()
    loops: dict[str, asyncio.AbstractEventLoop] = {}

    def _owner() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loops["loop"] = loop
        ready.set()
        loop.run_forever()
        loop.close()

    thread = threading.Thread(target=_owner, daemon=True)
    thread.start()
    assert ready.wait(5)
    loop = loops["loop"]
    adapter = WeixinClawbotAdapter(PlatformAccount(id="wx1", type="weixin_clawbot"))

    async def _fake_run() -> None:
        started.set()

    adapter._run = _fake_run  # type: ignore[method-assign]
    adapter.start_sync(loop)
    assert started.wait(5), "start_sync 未唤醒 owner loop"
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
