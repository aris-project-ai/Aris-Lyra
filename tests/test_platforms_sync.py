"""S9 接线：`/sync` 循环（首同步不回放 / m.direct 落盘 / 图片下载 / 自动进房）。

用假 client 喂同步响应，不连真网。同步循环永不正常返回，用 `_Stop` 让它停下来。
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from nio import RoomMessageText

import aris.platforms.dedup as dedup
import aris.platforms.state as state_mod
from aris.platforms.adapters.matrix import media
from aris.platforms.adapters.matrix import sync as sync_mod

BOT = "@bot:x"
GROUP_USERS = {BOT: None, "@alice:x": None, "@bob:x": None}


class _Stop(Exception):
    """让同步循环停下来。"""


class _FakeClient:
    def __init__(self, responses: list, rooms: dict) -> None:
        self.responses = list(responses)
        self.rooms = rooms
        self.joined: list[str] = []
        self.since_seen: list = []

    async def sync(self, timeout: int = 0, since: str | None = None):
        self.since_seen.append(since)
        if not self.responses:
            raise _Stop()
        return self.responses.pop(0)

    async def join(self, room_id: str):
        self.joined.append(room_id)
        return SimpleNamespace()  # 不是 JoinError = 成功


def _user(name: str = "") -> SimpleNamespace:
    return SimpleNamespace(display_name=name, invited=False)


def _room(users: dict, *, name: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        room_id="!r:x",
        own_user_id=BOT,
        name=name,
        canonical_alias=None,
        users=users,
        summary=None,
        messages={},
    )


def _event(body: str = "你好", *, sender: str = "@alice:x") -> RoomMessageText:
    return RoomMessageText.from_dict(
        {
            "content": {"msgtype": "m.text", "body": body},
            "event_id": "$ev_" + body,
            "sender": sender,
            "origin_server_ts": int(time.time() * 1000),
            "type": "m.room.message",
            "room_id": "!r:x",
        }
    )


def _image_event(*, size: int = 10) -> SimpleNamespace:
    """m.image 事件的替身（events.to_inbound 按 source 里的 msgtype 判定）。"""
    return SimpleNamespace(
        event_id="$img1",
        server_timestamp=int(time.time() * 1000),
        sender="@alice:x",
        source={
            "content": {"msgtype": "m.image", "url": "mxc://hs/abc", "info": {"size": size}},
            "event_id": "$img1",
            "sender": "@alice:x",
        },
    )


def _resp(
    *, events: list | None = None, invite: dict | None = None, account_data: list | None = None
):
    joined = (
        {} if events is None else {"!r:x": SimpleNamespace(timeline=SimpleNamespace(events=events))}
    )
    return SimpleNamespace(
        next_batch="t1",
        rooms=SimpleNamespace(join=joined, invite=dict(invite or {})),
        account_data_events=list(account_data or []),
    )


def _account(**kw) -> SimpleNamespace:
    base = {
        "id": "main",
        "user_id": BOT,
        "offline_replay_minutes": 60,
        "offline_replay_max_per_room": 50,
        "max_media_bytes": 20 * 1024 * 1024,
        "auto_join": False,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _run(
    client: _FakeClient, account: SimpleNamespace, *, since: str = "", state: dict | None = None
):
    """跑同步循环到假 client 的响应耗尽；返回 (入站, 房间快照, 落盘的状态)。"""
    inbox: list = []
    snapshots: list = []
    saved: dict = {"since": []}

    async def _go() -> None:
        with pytest.raises(_Stop):
            await sync_mod.sync_forever(
                client,
                account,
                on_inbound=inbox.append,
                on_rooms=snapshots.append,
                seen=set(),
                load_since=lambda: since,
                save_since=lambda token: saved["since"].append(token),
                load_state=lambda: dict(state or {}),
                save_state=lambda patch: saved.update(patch),
            )

    asyncio.run(_go())
    return inbox, snapshots, saved


@pytest.fixture(autouse=True)
def _no_real_dedup_table(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """跨进程去重走数据库；这里只验同步循环，判重一律放行。状态目录也指到临时目录。"""
    monkeypatch.setattr(dedup, "claim", lambda account, event_id, room_id: True)
    monkeypatch.setattr(state_mod, "account_dir", lambda account: tmp_path / "platforms" / account)


# ---------- 首同步 ----------


def test_first_sync_builds_rooms_without_replaying() -> None:
    """首次同步（无 since）只建房间清单，不回放历史消息（§4.4）。"""
    client = _FakeClient(
        [_resp(events=[_event()])], {"!r:x": _room({BOT: _user(), "@alice:x": _user("小明")})}
    )
    inbox, snapshots, saved = _run(client, _account(), since="")
    assert inbox == []
    assert len(snapshots) == 1
    assert snapshots[0][0].chat_type == "private"
    assert snapshots[0][0].candidates[0] == "小明"
    assert client.since_seen[0] is None, "首同步不带 since"
    assert saved["since"] == ["t1"]


def test_incremental_sync_delivers_events_with_room_info() -> None:
    """续传：事件照常入站，且带上按房间算出的聊天类型与显示名。"""
    client = _FakeClient([_resp(events=[_event()])], {"!r:x": _room(GROUP_USERS, name="摸鱼群")})
    inbox, snapshots, saved = _run(client, _account(), since="s0")
    assert client.since_seen[0] == "s0"
    assert len(inbox) == 1
    assert inbox[0].chat.chat_type == "group", "3 人群聊不该被当成私聊"
    assert inbox[0].chat.display_name == "摸鱼群"
    assert [c.chat_type for c in snapshots[0]] == ["group"]
    assert saved["since"] == ["t1"]


# ---------- m.direct ----------


def test_m_direct_is_persisted_and_wins_over_member_count() -> None:
    """m.direct 里登记过的房间判为私聊，即使成员多于 2 人；集合并落盘供下次续传用。"""
    direct = SimpleNamespace(type="m.direct", content={"@alice:x": ["!r:x"]})
    client = _FakeClient(
        [_resp(events=[_event()], account_data=[direct])], {"!r:x": _room(GROUP_USERS)}
    )
    inbox, _, saved = _run(client, _account(), since="s0")
    assert inbox[0].chat.chat_type == "private"
    assert saved["direct_rooms"] == ["!r:x"]


def test_direct_rooms_are_restored_from_saved_state() -> None:
    """带 since 续传不会再收到 m.direct 全量：用上一轮运行落盘的集合。"""
    client = _FakeClient([_resp(events=[_event()])], {"!r:x": _room(GROUP_USERS)})
    inbox, _, _ = _run(client, _account(), since="s0", state={"direct_rooms": ["!r:x"]})
    assert inbox[0].chat.chat_type == "private"


# ---------- 自动进房 ----------


def test_auto_join_accepts_invites_only_when_enabled() -> None:
    invited = {"!inv:x": SimpleNamespace(invite_state=SimpleNamespace(events=[]))}
    on = _FakeClient([_resp(invite=invited)], {"!r:x": _room(GROUP_USERS)})
    _run(on, _account(auto_join=True), since="s0")
    assert on.joined == ["!inv:x"]

    off = _FakeClient([_resp(invite=invited)], {"!r:x": _room(GROUP_USERS)})
    _run(off, _account(), since="s0")
    assert off.joined == []


# ---------- 图片下载 ----------


def test_image_is_downloaded_and_attached(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    calls: list = []

    async def _fake_download(client, mxc_uri, dest, max_bytes):
        calls.append((mxc_uri, dest, max_bytes))
        return tmp_path / "img.bin"

    monkeypatch.setattr(media, "download_image", _fake_download)
    client = _FakeClient([_resp(events=[_image_event()])], {"!r:x": _room(GROUP_USERS)})
    inbox, _, _ = _run(client, _account(), since="s0")

    assert len(inbox) == 1
    message = inbox[0]
    assert message.image_path == str(tmp_path / "img.bin")
    assert message.text == "[图片]"
    assert calls and calls[0][0] == "mxc://hs/abc"
    assert calls[0][1].name == "img1.bin"


def test_oversized_image_is_not_downloaded(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """明文声明的大小超过账号上限：不下载，给占位。"""
    calls: list = []

    async def _fake_download(client, mxc_uri, dest, max_bytes):
        calls.append(mxc_uri)
        return tmp_path / "img.bin"

    monkeypatch.setattr(media, "download_image", _fake_download)
    client = _FakeClient([_resp(events=[_image_event(size=1000)])], {"!r:x": _room(GROUP_USERS)})
    inbox, _, _ = _run(client, _account(max_media_bytes=100), since="s0")

    assert calls == []
    assert inbox[0].text == "[图片未下载]"
    assert inbox[0].image_path is None
