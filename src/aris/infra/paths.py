"""统一数据目录解析（唯一来源）。

优先级：ARIS_DATA_DIR（进程环境）> 开发树 ./data > 安装 ~/.aris-lyra。

开发树判定：仓库根同时存在 pyproject.toml 与 src/aris。打包后的入口
（arisl）会显式注入 ARIS_DATA_DIR，不依赖这个猜测。

本模块只回答「东西放哪」，不做业务；配置内容见 aris.infra.settings 与 aris.infra.toml。
"""

from __future__ import annotations

import os
from pathlib import Path

from . import branding


def _is_dev_tree(root: Path) -> bool:
    try:
        return (root / "pyproject.toml").exists() and (root / "src" / "aris").exists()
    except OSError, RuntimeError:
        return False


def _find_dev_root_via_cwd() -> Path | None:
    try:
        cwd = Path.cwd().resolve()
        if _is_dev_tree(cwd):
            return cwd
    except OSError, RuntimeError:
        pass
    return None


def _find_dev_root_via_file() -> Path | None:
    try:
        here = Path(__file__).resolve()
        parents = [
            here.parent.parent.parent.parent,
            here.parent.parent.parent,
            here.parent.parent,
            here.parent,
        ]
        for cand in parents:
            if _is_dev_tree(cand):
                return cand
    except OSError, RuntimeError:
        pass
    return None


def data_root() -> Path:
    env = os.environ.get("ARIS_DATA_DIR", "").strip()
    if env:
        return Path(env).expanduser().resolve()

    cwd_dev = _find_dev_root_via_cwd()
    if cwd_dev is not None:
        return (cwd_dev / "data").resolve()

    file_dev = _find_dev_root_via_file()
    if file_dev is not None:
        try:
            cwd = Path.cwd().resolve()
            # 只有在当前工作目录位于该开发树内时才认为是开发模式
            cwd.relative_to(file_dev)
            return (file_dev / "data").resolve()
        except OSError, RuntimeError, ValueError:
            pass

    return (Path.home() / branding.DATA_DIR_NAME).expanduser().resolve()


def config_dir() -> Path:
    return data_root() / "config"


def state_dir() -> Path:
    return data_root() / "state"


def logs_dir() -> Path:
    return data_root() / "logs"


def settings_file() -> Path:
    return config_dir() / "settings.toml"


def secrets_file() -> Path:
    return config_dir() / "secrets.toml"


def characters_dir() -> Path:
    return data_root() / "characters"


def skills_dir() -> Path:
    return data_root() / "skills"


def models_dir() -> Path:
    return data_root() / "models"


def runtime_dir() -> Path:
    """推理运行时目录（`<data>/runtime/`）：每个后端一个隔离 venv（S5）。"""
    return data_root() / "runtime"


def memory_dir() -> Path:
    """记忆模块数据目录（`<data>/memory/`）：lite 库文件与媒体文件。

    full 后端的表在 `pgdata/` 里（每库一个 schema），不在这里；这里只放
    不依赖 PG 的东西，好让 memory-lite 用户也能用。
    """
    return data_root() / "memory"


def notes_dir() -> Path:
    return data_root() / "notes"


# 随包种子模板：用户配置缺失时作为默认值来源，也用于首次启动播种
SEED_CONFIG_DIR = Path(__file__).resolve().parent.parent / "seed" / "config"


def seed_config_file(name: str) -> Path | None:
    """返回某个配置的种子模板路径（没有该模板时返回 None）。"""
    p = SEED_CONFIG_DIR / name
    return p if p.is_file() else None


# 启动播种的配置文件清单（固定枚举；decision / skills 等模板只作缺省回退，暂不播种）
CONFIG_FILES: tuple[str, ...] = (
    "settings.toml",
    "modules.toml",
    "autorun.toml",
    "chat.toml",
    "multimodal.toml",
    "search.toml",
    "logging.toml",
    "audit.toml",
    "notify.toml",
    "store.toml",
    "knowledge.toml",
    "memory.toml",
    "compact.toml",
    "tools.toml",
    "serve.toml",
    "webui.toml",
    "secrets.toml",
    "providers.toml",
    "search_engines.toml",
    "mcp.toml",
    "backup.toml",
    "inference.toml",
    "network.toml",
    "platforms.toml",
)


def seed_config() -> list[str]:
    """把种子模板幂等播种到 data/config/ 根（只补缺失，不覆盖用户改动）。

    secrets.toml 新建后置 0600。返回本次真正新建的文件名列表（供启动清单打印）。
    """
    from loguru import logger

    created: list[str] = []
    if not SEED_CONFIG_DIR.is_dir():
        return created

    try:
        config_dir().mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning(f"配置目录创建失败（{config_dir()}）：{exc}；改用随包模板的默认值")
        return created

    _warn_legacy_profile_dirs()
    for filename in CONFIG_FILES:
        seed = seed_config_file(filename)
        if seed is None:
            continue
        target = config_dir() / filename
        if target.exists():
            continue
        try:
            target.write_bytes(seed.read_bytes())
        except OSError as exc:
            logger.warning(f"播种配置失败（{filename}）：{exc}")
            continue
        if filename == "secrets.toml":
            try:
                target.chmod(0o600)
            except OSError as exc:
                logger.warning(f"secrets.toml 权限设置失败：{exc}")
        created.append(filename)
    return created


def _warn_legacy_profile_dirs() -> None:
    """旧配置档目录检测：配置档已移除，子目录里的文件不再生效。"""
    from loguru import logger

    root = config_dir()
    try:
        stale = [p.name for p in root.iterdir() if p.is_dir() and any(p.iterdir())]
    except OSError:
        return
    if stale:
        logger.warning(
            "检测到旧配置档目录（{}）：配置档已移除，这些目录里的文件不再生效；"
            "请把需要的文件合并回 {} 根后删除目录".format(", ".join(sorted(stale)), root)
        )


# ---------- data/ 分层（可迁移性 D14） ----------
#
# 换机 = 新机 git clone → 用备份恢复（`aris backup restore` 或 WebUI 备份页）→ uv run aris serve。
# 手工拷 data/ 目录也能起（同一套分层约束），但**备份才是正式路径**：
# manifest 带版本与校验、能回滚、能跨版本判定兼容性，裸拷贝这些都做不到。
# 必须带的目录启动时幂等创建；可重建的东西丢了自动重获取。

# 启动时幂等创建的目录（相对 data_dir）；其余由各模块首次使用时自建
REQUIRED_DIRS: tuple[str, ...] = ("characters", "skills", "autorun")

# 必须随 data/ 一起搬走的项（缺失只提示，不代为创建）
CARRIED_PATHS: tuple[str, ...] = (
    "pgdata",
    "knowledge",
    "characters",
    "skills",
    "autorun",
    "config",
)

# 可重建的项（不必带；换机后自动获取 / 重算）
REBUILDABLE_PATHS: tuple[str, ...] = ("pg", "bin", "models", "runtime", "logs", "state")


def ensure_dirs(data_dir: Path | str) -> list[str]:
    """幂等创建必须的目录，返回**本次真正新建**的相对路径（供日志）。"""
    created: list[str] = []
    for rel in REQUIRED_DIRS:
        target = Path(data_dir) / rel
        if not target.exists():
            target.mkdir(parents=True, exist_ok=True)
            created.append(rel)
    return created


def missing_carried(data_dir: Path | str) -> list[str]:
    """列出「必须带但当前不存在」的项（空列表 = 分层完整）。

    ``pgdata`` / ``knowledge`` 首次运行时本来就不存在，故调用方（serve 探针 /
    ``aris doctor``）应把结果当作**提示**而不是错误。
    """
    root = Path(data_dir)
    return [rel for rel in CARRIED_PATHS if not (root / rel).exists()]
