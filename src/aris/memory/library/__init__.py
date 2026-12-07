"""记忆库（library）：元信息、物理位置、逐库迁移、实例注册。

- `meta.py` —— `memory_library` 单行自描述（库自己说自己是什么）；
- `layout.py` —— 物理位置由 `library_id` 推导（schema / sqlite 文件）；
- `upgrade.py` —— 逐库迁移执行器（`memory_migrations`，不用全局跟踪表）；
- `registry.py` —— 库 → 后端实例（打开 / 热重载 / 关闭）。
"""

from __future__ import annotations

from .layout import (
    LibraryLocation,
    LibraryPathError,
    libraries_root,
    list_sqlite_files,
    locate,
    media_root,
    schema_name,
    sqlite_path,
    validate_library_id,
)
from .meta import (
    BACKEND_FULL,
    BACKEND_LITE,
    BACKENDS,
    LibraryError,
    LibraryMeta,
    row_to_meta,
)

__all__ = [
    "BACKENDS",
    "BACKEND_FULL",
    "BACKEND_LITE",
    "LibraryError",
    "LibraryLocation",
    "LibraryMeta",
    "LibraryPathError",
    "libraries_root",
    "list_sqlite_files",
    "locate",
    "media_root",
    "row_to_meta",
    "schema_name",
    "sqlite_path",
    "validate_library_id",
]
