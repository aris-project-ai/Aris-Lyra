"""xllamacpp 后端（决策模型）。

`worker_side.py` 跑在 worker venv 里，**不 import aris**；绑定入口是 `handle_systemone()`。
llama-cpp-python 没有这个入口（T10 spike 实测），所以决策模型只能走这条。
"""

from __future__ import annotations

__all__: list[str] = []
