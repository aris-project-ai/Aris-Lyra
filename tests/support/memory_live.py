"""真模型记忆测试的共用脚手架（`tests/live` 与 `tests/regression`）。

只给「依赖真实模型」的用例用，默认都不进 CI：

- `lite_library`：临时 `<data>` 下的 lite 记忆库（不需要 PG）；
- `patch_store`：lite 路径不需要 PG 连接，把 `extract` 的 `store.connect` 换成空上下文；
- `segments`：把回归样例的对白转成 `extract_events` 的输入段；
- `extraction_loop`：挂维护工具的 `AgentLoop`；
- `run_extract`：跑一次抽取并读回写下的条目。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import Any

from aris.memory.maintain import tools as maintenance

# 样例没给时间时的兜底（真实时间由每条消息自带）
_DEFAULT_AT = "2026-12-01T20:00:00+08:00"


def providers_engine():
    """按当前 providers 配置建引擎；维护调用不需要首字占位。"""
    from aris.core.llm.config import load_providers
    from aris.core.llm.engine import LLMEngine
    from aris.infra.settings import get_settings

    providers = load_providers(get_settings().llm_providers_file)
    return LLMEngine(providers, timeout=300.0, first_token_stall=3600.0)


@contextmanager
def lite_library(tmp_path, monkeypatch) -> Iterator[tuple[str, Any]]:
    """建一个临时 lite 库；退出时关后端、清缓存。"""
    from aris.infra import paths
    from aris.memory.backends.lite import LiteBackend
    from aris.memory.library import layout, registry, upgrade
    from aris.memory.migrations import MigrationContext

    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    library_id = str(uuid.uuid4())
    path = layout.sqlite_path(library_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    backend = LiteBackend(path)
    upgrade.run(backend._conn, MigrationContext(backend="lite", embedding_dim=0))
    backend._conn.execute(
        "INSERT INTO memory_library (library_id, name, backend, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (library_id, "live", "lite", "2026-12-09T00:00:00", "2026-12-09T00:00:00"),
    )
    backend._conn.commit()
    registry.close_all()
    try:
        yield library_id, backend
    finally:
        registry.close_all()
        backend.close()


@contextmanager
def patch_store(monkeypatch) -> Iterator[None]:
    """lite 不需要 PG 连接：把 extract 的 store.connect 换成空上下文。"""

    @contextmanager
    def _connect(name, *args, **kwargs):
        assert name == "store.connect"
        yield None

    monkeypatch.setattr("aris.memory.maintain.extract.call", _connect)
    yield


def segments(dialogue: list[dict[str, Any]], *, cid: str) -> list[dict[str, Any]]:
    """回归样例 / live 对白 → `extract_events` 的输入段（ref 必须唯一）。"""
    out: list[dict[str, Any]] = []
    for index, item in enumerate(dialogue):
        role = str(item.get("role") or "user")
        out.append(
            {
                "role": role,
                "content": str(item.get("content") or ""),
                "ref": str(item.get("ref") or f"{cid}:{index}"),
                "occurred_at": str(item.get("occurred_at") or item.get("at") or _DEFAULT_AT),
                "session_id": str(item.get("session_id") or cid),
            }
        )
    return out


def extraction_loop(*, declared: bool = True):
    """挂维护工具的 AgentLoop（`declared=False` 是探针：工具不在数组里也能否被调用）。"""
    from aris.behavior import AgentLoop, ToolRegistry

    registry = ToolRegistry()
    for spec in maintenance.maintenance_tools():
        registry.register_spec(replace(spec, enabled=True) if declared else spec)
    return AgentLoop(providers_engine(), registry=registry, max_rounds=4)


def run_extract(
    backend: Any,
    library_id: str,
    dialogue: list[dict[str, Any]],
    model_id: str,
    *,
    cid: str,
    max_events: int = 5,
    declared: bool = True,
) -> tuple[Any, list[Any]]:
    """跑一次事件抽取，返回（统计结果，该 cid 写下的条目）。"""
    from aris.memory.maintain.extract import extract_events

    result = extract_events(
        cid,
        library_id,
        segments(dialogue, cid=cid),
        model_id=model_id,
        # 维护调用不需要思考链；"none" 原样透传为 reasoning_effort=none
        runner=partial(extraction_loop(declared=declared).iter_events, thinking="none"),
        max_events=max_events,
        now=datetime.now(UTC),
    )
    entries = backend.fetch_entries(cid)
    return result, entries


__all__ = [
    "extraction_loop",
    "lite_library",
    "patch_store",
    "providers_engine",
    "run_extract",
    "segments",
]
