"""S10 T18：记忆 / 历史 / 角色三个 WebUI 页面的路由测试。

全部走真实 FastAPI 应用（TestClient）：
- `<data>` 落到临时目录，角色仓库重置后使用临时目录；
- 记忆库用 lite 文件，证明页面读写不需要 PG；
- 历史页在 PG 不可用时也要正常渲染（区域级降级，不 500）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from aris.webui import rate_limit

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr("aris.webui.auth._legacy_password", lambda: "test-pass")
    monkeypatch.setattr(rate_limit.login_limiter, "_attempts", {})

    from aris.infra import paths
    from aris.infra.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    (tmp_path / "data").mkdir(parents=True)
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)

    import aris.infra.toml as cfgtoml

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True)
    monkeypatch.setattr(cfgtoml, "config_dir", lambda: cfg_dir)
    monkeypatch.setattr(paths, "config_dir", lambda: cfg_dir)

    from aris.character import carrier

    carrier.reset_store()
    from fastapi.testclient import TestClient

    from aris.webui import create_app

    with TestClient(create_app(), follow_redirects=False) as http:
        http.post("/login", data={"password": "test-pass"})
        yield http
    carrier.reset_store()


def _make_lite_library(tmp_path, *, with_person: bool = False) -> str:
    """建一个 lite 记忆库，返回 library_id；可选塞一个带事实的人物。"""
    from aris.memory.backends.base import EntityRow
    from aris.memory.backends.lite import LiteBackend
    from aris.memory.facts import writer
    from aris.memory.library import registry, upgrade
    from aris.memory.migrations import MigrationContext

    library_id = str(uuid.uuid4())
    path = tmp_path / "memory" / "libraries" / f"{library_id}.sqlite"
    path.parent.mkdir(parents=True)
    backend = LiteBackend(path)
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.execute(
        "INSERT INTO memory_library (library_id, name, backend, embedding_dim,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (library_id, "页面验收库", "lite", 0, NOW.isoformat(), NOW.isoformat()),
    )
    if with_person:
        entity_id = backend.upsert_entity(
            EntityRow(
                entity_id="",
                cid="page01",
                type="person",
                name="老张",
                first_seen=NOW,
                last_seen=NOW,
            )
        )
        writer.write_fact(
            backend,
            "page01",
            subject_id=entity_id,
            predicate="lives_in",
            object_literal="上海",
            confidence=0.9,
            source_kind="stated",
            evidence="他说住在上海",
            valid_from=NOW,
        )
    backend._conn.commit()
    backend.close()
    registry.close_all()
    return library_id


def test_empty_pages_render(client) -> None:
    for url in ("/memory", "/history", "/characters"):
        response = client.get(url)
        assert response.status_code == 200, url
        assert "Traceback" not in response.text


def test_character_create_and_memory_tabs(client, tmp_path) -> None:
    created = client.post(
        "/characters/create",
        data={"name": "页面角色", "cid": "page01", "persona_text": "你是验收角色"},
    )
    assert created.status_code == 303
    assert "page01" in created.headers["location"]

    page = client.get("/characters?cid=page01")
    assert page.status_code == 200
    assert "页面角色" in page.text

    # 未绑定记忆库：记忆页给出 uninitialized 空态
    memory = client.get("/memory?character=page01")
    assert memory.status_code == 200
    assert "还没有绑定记忆库" in memory.text

    library_id = _make_lite_library(tmp_path)
    bound = client.post(
        "/characters/update",
        data={"cid": "page01", "action": "library", "value": library_id},
    )
    assert bound.status_code == 303

    for tab in ("events", "people", "statistics", "notes", "more"):
        response = client.get(f"/memory?character=page01&tab={tab}")
        assert response.status_code == 200, tab
        assert "Traceback" not in response.text


def test_people_tab_renders_card(client, tmp_path) -> None:
    client.post("/characters/create", data={"name": "人物角色", "cid": "page01"})
    library_id = _make_lite_library(tmp_path, with_person=True)
    client.post(
        "/characters/update", data={"cid": "page01", "action": "library", "value": library_id}
    )
    page = client.get("/memory?character=page01&tab=people")
    assert page.status_code == 200
    assert "老张" in page.text
    assert "住哪" in page.text and "上海" in page.text


def test_note_write_via_page(client, tmp_path) -> None:
    client.post("/characters/create", data={"name": "笔记角色", "cid": "note01"})
    client.post(
        "/memory/note",
        data={"character": "note01", "action": "write", "content": "验收标题\n正文"},
    )
    page = client.get("/memory?character=note01&tab=notes")
    assert page.status_code == 200
    assert "验收标题" in page.text


def test_history_views_degrade_without_pg(client) -> None:
    client.post("/characters/create", data={"name": "历史角色", "cid": "hist01"})
    small = client.get("/history?character=hist01&view=small")
    assert small.status_code == 200
    assert "Traceback" not in small.text
    large = client.get("/history?character=hist01&view=large")
    assert large.status_code == 200
    assert "Traceback" not in large.text


def test_character_create_with_new_library(client, tmp_path) -> None:
    """创建角色时可顺手新建记忆库（契约 §4.8 的「新建 / 复用」入口）。"""
    response = client.post(
        "/characters/create",
        data={
            "name": "新库角色",
            "cid": "newlib01",
            "library_name": "页面新库",
            "library_backend": "memory-lite",
        },
    )
    assert response.status_code == 303
    files = list((tmp_path / "memory" / "libraries").glob("*.sqlite"))
    assert len(files) == 1
    library_id = files[0].stem
    page = client.get("/characters?cid=newlib01")
    assert library_id in page.text
