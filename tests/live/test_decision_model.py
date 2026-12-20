"""C 类：真决策模型（systemone）走通实体消歧。

运行：ARIS_LIVE=1 uv run pytest tests/live/test_decision_model.py -m live -q

前提：`decision.toml` 配了 model，且该提供方可达（本地 Ollama 的 d1 即可）。
"""

from __future__ import annotations

import pytest


@pytest.mark.live
def test_decision_model_judges_same_entity() -> None:
    from aris.infra.toml import config_path
    from aris.memory.facts import entities

    if config_path("decision.toml") is None:
        pytest.skip("未配置 decision.toml")
    assert entities._decision_same("老张", "张哥") is True
    assert entities._decision_same("老张", "苹果手机") is False
