"""记忆抽取回归样例（手动跑，默认不收集）。

运行：

```bash
ARIS_MEMORY_REGRESSION=1 ARIS_LIVE_MODEL=deepseek/deepseek-flash \\
  uv run pytest tests/regression/memory_extract -q -m memory_regression
```

断言只做确定性检查：事件条数范围、要点命中、反例不得出现。不做 LLM 评分，
也不验收「像不像」。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from support import memory_live
from support.live import live_model

CASES = Path(__file__).with_name("cases.jsonl")


@pytest.fixture
def lite_library(tmp_path, monkeypatch):
    with memory_live.lite_library(tmp_path, monkeypatch) as pair:
        yield pair


@pytest.fixture
def fake_store(monkeypatch):
    with memory_live.patch_store(monkeypatch):
        yield


def _cases() -> list[dict]:
    return [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line]


@pytest.mark.memory_regression
def test_regression_cases(lite_library, fake_store) -> None:
    """逐例跑真模型抽取，汇总失败（一次跑完所有样例，不只报第一条）。"""
    library_id, backend = lite_library
    failures: list[str] = []
    for case in _cases():
        _result, entries = memory_live.run_extract(
            backend,
            library_id,
            case["dialogue"],
            live_model(),
            cid=case["id"],
            max_events=8,
        )
        text = "\n".join(f"{entry.content} {entry.brief or ''}" for entry in entries)
        expect = case["expect"]
        count = len(entries)
        if not expect["min_events"] <= count <= expect["max_events"]:
            failures.append(
                f"{case['id']}: 事件条数 {count} 不在 {expect['min_events']}~{expect['max_events']}"
            )
        failures.extend(
            f"{case['id']}: 缺少要点「{point}」"
            for point in expect.get("must_include", [])
            if point not in text
        )
        failures.extend(
            f"{case['id']}: 出现了不该有的「{point}」"
            for point in expect.get("must_not_include", [])
            if point in text
        )
    assert not failures, "\n".join(failures)
