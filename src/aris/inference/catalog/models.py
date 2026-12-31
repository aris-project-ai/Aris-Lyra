"""本地模型目录：四层结构（S5 §4「四层」）。

```text
model      基座身份：显示名 / 上游仓库 / license / verified / 能力；「同一模型单实例」按这层判定
artifact   格式 + 量化 + 文件清单（path / sha256 / size）+ min_vram_mb
backend    能跑该 artifact 的后端（由格式决定，可多个）
runtime    实际安装的运行时（backend × variant × version）
```

**能力不让人手写**（S5 §4「能力来源」）：这里只记录人工能定的两样——`verified` 与
`min_vram_mb`（标来源）；其余从模型文件元数据 / 下载源 API / 后端声明推导。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

# 一个模型目录下的清单文件名（与 runtime.json 刻意不同名：一个在 models/，一个在 runtime/）
MANIFEST = "manifest.json"

# 合法 model id（也是目录名）：小写字母 / 数字 / 点 / 连字符 / 下划线
_MODEL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

# 格式 → 可用的后端（S5 §4「四层」：backend 由格式决定，可多个）
FORMAT_BACKENDS: dict[str, tuple[str, ...]] = {
    "gguf": ("llama_cpp",),
    "safetensors": ("llama_cpp",),
    "onnx": ("onnx_runtime",),
}

# 决策模型的后端：**只有 xllamacpp**（llama-cpp-python 无 systemone 入口，T10 实测）
DECISION_BACKEND = "xllamacpp"


def backends_for(fmt: str, capabilities: tuple[str, ...] = ()) -> tuple[str, ...]:
    """按格式 + 能力决定后端：决策模型走 xllamacpp，其余按格式。"""
    if "decision" in capabilities and fmt == "gguf":
        return (DECISION_BACKEND,)
    return FORMAT_BACKENDS.get(fmt, ())


class CatalogError(RuntimeError):
    """模型目录操作失败：`code` 落在 `model.*` 命名空间。"""

    code = "model.error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        if code is not None:
            self.code = code
        super().__init__(message)


def valid_model_id(model_id: str) -> bool:
    """model id 是否合法（同时决定它能否当目录名）。"""
    return bool(_MODEL_ID_RE.match(model_id))


@dataclass(frozen=True, slots=True)
class ModelFile:
    """artifact 里的一个文件。"""

    path: str  # 相对 artifact 目录
    sha256: str = ""
    size: int = 0

    def as_dict(self) -> dict[str, Any]:
        """JSON 安全视图。"""
        return {"path": self.path, "sha256": self.sha256, "size": self.size}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModelFile:
        """从 manifest 还原。"""
        return cls(
            path=str(data.get("path", "")),
            sha256=str(data.get("sha256", "")),
            size=int(data.get("size", 0) or 0),
        )


@dataclass(frozen=True, slots=True)
class Artifact:
    """同一基座的一种具体产物（BF16 与 Q4_K_M 是两个 artifact）。"""

    id: str
    format: str = "gguf"
    quantization: str = ""
    files: tuple[ModelFile, ...] = ()
    min_vram_mb: int = 0
    # 下载源（HF / ModelScope 的仓库与文件名），空 = 本地导入
    source_repo: str = ""
    source_revision: str = ""
    # **高级选项**（S5 §12）：用户手写的加载参数，默认空；写入后必须记日志。
    # 不做「我知道风险，放行」这类通用权限开关——只允许具体参数，不允许任意代码。
    advanced_params: dict[str, Any] = field(default_factory=dict)

    @property
    def backends(self) -> tuple[str, ...]:
        """该格式能被哪些后端加载。"""
        return FORMAT_BACKENDS.get(self.format, ())

    @property
    def total_bytes(self) -> int:
        """全部文件体积之和。"""
        return sum(item.size for item in self.files)

    def as_dict(self) -> dict[str, Any]:
        """JSON 安全视图。"""
        return {
            "id": self.id,
            "format": self.format,
            "quantization": self.quantization,
            "files": [item.as_dict() for item in self.files],
            "min_vram_mb": self.min_vram_mb,
            "source_repo": self.source_repo,
            "source_revision": self.source_revision,
            "advanced_params": dict(self.advanced_params),
            "backends": list(self.backends),
            "total_bytes": self.total_bytes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Artifact:
        """从 manifest 还原。"""
        return cls(
            id=str(data.get("id", "")),
            format=str(data.get("format", "gguf")),
            quantization=str(data.get("quantization", "")),
            files=tuple(ModelFile.from_dict(item) for item in data.get("files", [])),
            min_vram_mb=int(data.get("min_vram_mb", 0) or 0),
            source_repo=str(data.get("source_repo", "")),
            source_revision=str(data.get("source_revision", "")),
            advanced_params=dict(data.get("advanced_params") or {}),
        )


@dataclass
class ModelEntry:
    """一个本地模型（用户可见条目）。"""

    id: str
    display_name: str = ""
    repo: str = ""
    license: str = ""
    verified: bool = False
    notes: str = ""
    # 能力：chat / embedding / decision / full_duplex(v1.x) / tools / vision / audio
    capabilities: tuple[str, ...] = ()
    artifacts: list[Artifact] = field(default_factory=list)
    # 当前选中的 artifact（同一模型单实例：切 artifact = 卸载再加载）
    current_artifact: str = ""

    @property
    def kind(self) -> str:
        """对外展示的类型（取第一个能力）。"""
        if "embedding" in self.capabilities:
            return "embedding"
        if "decision" in self.capabilities:
            return "decision"
        if "full_duplex" in self.capabilities:
            return "full_duplex"
        return "chat"

    def backends_of(self, artifact: Artifact) -> tuple[str, ...]:
        """该模型用这个 artifact 时能跑的后端（决策模型与 chat 走不同后端）。"""
        return backends_for(artifact.format, self.capabilities)

    def artifact(self, artifact_id: str | None = None) -> Artifact | None:
        """按 id 取 artifact；缺省取 current_artifact，都没有则取第一个。

        显式指定了 id 但不存在时，**同样回退**到 current → 第一个：调用方
        「问一个历史 id」不该让整个模型变成不可用。
        """
        for wanted in (artifact_id, self.current_artifact):
            if not wanted:
                continue
            for item in self.artifacts:
                if item.id == wanted:
                    return item
        return self.artifacts[0] if self.artifacts else None

    def as_dict(self) -> dict[str, Any]:
        """JSON 安全视图（WebUI / CLI 共用）。"""
        return {
            "id": self.id,
            "display_name": self.display_name or self.id,
            "repo": self.repo,
            "license": self.license,
            "verified": self.verified,
            "notes": self.notes,
            "capabilities": list(self.capabilities),
            "kind": self.kind,
            # 四层（S5 §4）：model 层给出候选 backend，artifact 层给出 runtime 变体
            "backends": sorted({b for a in self.artifacts for b in self.backends_of(a)}),
            "current_artifact": self.current_artifact,
            "artifacts": [item.as_dict() for item in self.artifacts],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModelEntry:
        """从 manifest 还原。"""
        return cls(
            id=str(data.get("id", "")),
            display_name=str(data.get("display_name", "")),
            repo=str(data.get("repo", "")),
            license=str(data.get("license", "")),
            verified=bool(data.get("verified", False)),
            notes=str(data.get("notes", "")),
            capabilities=tuple(data.get("capabilities", ())),
            artifacts=[Artifact.from_dict(item) for item in data.get("artifacts", [])],
            current_artifact=str(data.get("current_artifact", "")),
        )


@dataclass(frozen=True, slots=True)
class ModelPath:
    """一个模型在磁盘上的位置。"""

    root: Path
    model_id: str

    @property
    def dir(self) -> Path:
        """`<models>/<model_id>`。"""
        return self.root / self.model_id

    @property
    def manifest(self) -> Path:
        """`<models>/<model_id>/manifest.json`。"""
        return self.dir / MANIFEST

    def artifact_dir(self, artifact_id: str) -> Path:
        """某个 artifact 的文件目录。"""
        return self.dir / artifact_id


def models_root() -> Path:
    """`<data>/models/`（路径解析集中在 infra）。"""
    from ...infra import paths

    return paths.models_dir()


def path_for(model_id: str, *, root: Path | None = None) -> ModelPath:
    """构造某模型的目录位置（不创建）。"""
    return ModelPath(root=models_root() if root is None else root, model_id=model_id)


def read_entry(model_id: str, *, root: Path | None = None) -> ModelEntry | None:
    """读一个模型的 manifest；缺失或损坏返回 None。"""
    target = path_for(model_id, root=root)
    try:
        data = json.loads(target.manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        if target.manifest.exists():
            logger.warning(f"模型清单损坏 {target.manifest}：{exc}")
        return None
    return ModelEntry.from_dict(data)


def write_entry(entry: ModelEntry, *, root: Path | None = None) -> Path:
    """写一个模型的 manifest（原子写）。"""
    if not valid_model_id(entry.id):
        raise CatalogError(
            f"model id 非法：{entry.id!r}（只允许小写字母 / 数字 / . / - / _，1..64 位）",
            code="model.invalid_id",
        )
    target = path_for(entry.id, root=root)
    target.dir.mkdir(parents=True, exist_ok=True)
    tmp = target.manifest.with_suffix(".tmp")
    tmp.write_text(json.dumps(entry.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target.manifest)
    return target.manifest


def list_entries(*, root: Path | None = None) -> list[ModelEntry]:
    """列出全部本地模型（按 id 排序）。"""
    base = models_root() if root is None else root
    if not base.is_dir():
        return []
    found: list[ModelEntry] = []
    for child in sorted(p for p in base.iterdir() if p.is_dir()):
        entry = read_entry(child.name, root=base)
        if entry is not None:
            found.append(entry)
    return found


def references_to(model_id: str) -> list[str]:
    """列出配置里指向该模型的引用（删模型前的安全检查）。

    只读配置、不猜业务语义：这里是 `inference` 能看到的全部引用点。角色 / fallback
    等属于别的模块，S11 之后由它们自己往这里加。
    """
    references: list[str] = []
    try:
        from ..conf import get_inference_config

        cfg = get_inference_config()
        if cfg.default_embedding_model.strip() == model_id:
            references.append("inference.toml 的 default_embedding_model")
    except Exception:  # noqa: BLE001 —— 配置读不到不该让删除失败
        pass
    try:
        import tomllib

        from ...infra.toml import config_path

        path = config_path("decision.toml")
        if path is not None and path.is_file():
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            model = str(data.get("model", "") or "")
            if model.startswith("local/") and model.split("/", 1)[1] == model_id:
                references.append("decision.toml 的 model")
    except Exception:  # noqa: BLE001
        pass
    return references


def remove_entry(model_id: str, *, root: Path | None = None, force: bool = False) -> bool:
    """删除一个模型（含文件）；返回是否真的删了。

    **被引用时拒绝删除并列出引用位置**（`plan` §4.29）：删掉在用的模型会静默弄坏别处。
    目前能查到的引用是配置里的 `default_embedding_model` 与 `decision.model`；
    角色绑定 / fallback 链等由各自模块在 S11 之后接入 `references_to()`。
    """
    import shutil

    target = path_for(model_id, root=root)
    if not target.dir.is_dir():
        return False
    if not force:
        references = references_to(model_id)
        if references:
            raise CatalogError(
                f"模型 {model_id} 仍被引用，拒绝删除：{'; '.join(references)}"
                "（确认要删就先改配置，或加 --force）",
                code="model.in_use",
            )
    shutil.rmtree(target.dir, ignore_errors=True)
    logger.info(f"已删除本地模型 {model_id}（{target.dir}）")
    return True


__all__ = [
    "FORMAT_BACKENDS",
    "MANIFEST",
    "Artifact",
    "CatalogError",
    "ModelEntry",
    "ModelFile",
    "ModelPath",
    "list_entries",
    "models_root",
    "path_for",
    "read_entry",
    "remove_entry",
    "valid_model_id",
    "write_entry",
]
