"""模型目录：四层结构（model / artifact / backend / runtime）+ 推荐清单。

- `models.py`：`ModelEntry` / `Artifact` / `ModelFile`，读写 `<data>/models/<id>/manifest.json`；
- `recommended.py`：内置推荐清单（**只有 embedding**；chat / 决策 v1.0 不预置）。

**v1 不做用户自带后端**（S5 §3）：`Artifact.backends` 由格式决定，用户不能自定义。
"""

from __future__ import annotations

from .models import (
    DECISION_BACKEND,
    FORMAT_BACKENDS,
    Artifact,
    CatalogError,
    ModelEntry,
    ModelFile,
    ModelPath,
    backends_for,
    list_entries,
    models_root,
    path_for,
    read_entry,
    remove_entry,
    valid_model_id,
    write_entry,
)
from .recommended import RECOMMENDED, Recommended, default_embedding, recommended_for

__all__ = [
    "DECISION_BACKEND",
    "FORMAT_BACKENDS",
    "RECOMMENDED",
    "Artifact",
    "CatalogError",
    "ModelEntry",
    "ModelFile",
    "ModelPath",
    "Recommended",
    "backends_for",
    "default_embedding",
    "list_entries",
    "models_root",
    "path_for",
    "read_entry",
    "recommended_for",
    "remove_entry",
    "valid_model_id",
    "write_entry",
]
