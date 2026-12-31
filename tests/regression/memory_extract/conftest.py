"""记忆抽取回归样例（默认不收集）。

只有设 `ARIS_MEMORY_REGRESSION=1` 才把用例文件卷进来；它依赖真实模型，
永不进 CI（`MEMORY.md` §11）。
"""

from __future__ import annotations

import os

collect_ignore = (
    [] if os.environ.get("ARIS_MEMORY_REGRESSION") == "1" else ["test_memory_extract_regression.py"]
)
