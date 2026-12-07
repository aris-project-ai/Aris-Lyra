"""配置档（profile）——把「随档配置」与「全局配置」分开（S4）。

契约见 `docs/process/v1.0.0-plan.md` §3.2。

- 每个配置档一个目录 `<data>/config/<cfid>/`；
- 当前档由 `<data>/config/active`（单行 cfid）决定；
- 默认档 cfid 固定 **`normalconfig`**：内容可改，但 cfid 不变、不可删；
- **随档**文件放 `<data>/config/<cfid>/`；**全局**文件留 `<data>/config/` 根。

为什么放 `infra` 而不是做成可关模块：每个模块都要读配置，配置档若能被 modules.toml
关掉，其它模块就没法定位自己的配置了（AGENTS §6「模块可单独关闭」冲突）；
`infra` 对所有模块放行，天然合适，也不需要模块开关 / register() / 总线服务。
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from . import paths

ACTIVE_FILE = "active"
DEFAULT_CFID = "normalconfig"

# cfid 合法字符：小写字母、数字、连字符、下划线；1..32 位
_CFID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")

# 随档：各配置档各自一份（角色怎么说、怎么记）
PROFILE_FILES: tuple[str, ...] = (
    "settings.toml",
    "modules.toml",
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
)

# 全局：不随档（这台机器怎么对外、连了谁、密钥）
GLOBAL_FILES: tuple[str, ...] = (
    "serve.toml",
    "webui.toml",
    "secrets.toml",
    "providers.toml",
    "search_engines.toml",  # 引擎注册表：这台机器对外连了谁，不随档
    "mcp.toml",
    "backup.toml",
    "inference.toml",
    "network.toml",
    "platforms.toml",  # 消息平台账号与聊天覆盖；不随档（账号跟着机器走）
)


class ProfileError(RuntimeError):
    """配置档操作失败（可展示给用户）。"""


@dataclass(frozen=True)
class ProfileInfo:
    """一个配置档。"""

    cfid: str
    path: Path
    is_active: bool
    is_default: bool


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------


def config_root() -> Path:
    """配置根目录（`<data>/config`）。"""
    return paths.config_dir()


def active_file() -> Path:
    """`<data>/config/active`。"""
    return config_root() / ACTIVE_FILE


def profile_dir(cfid: str) -> Path:
    """某个配置档的目录。"""
    return config_root() / cfid


def is_profile_file(filename: str) -> bool:
    """该文件是否随档。"""
    return filename in PROFILE_FILES


def is_global_file(filename: str) -> bool:
    """该文件是否全局。"""
    return filename in GLOBAL_FILES


def valid_cfid(cfid: str) -> bool:
    """cfid 是否合法（小写字母 / 数字 / 连字符 / 下划线，1..32 位）。"""
    return bool(_CFID_RE.match(cfid))


# ---------------------------------------------------------------------------
# active 解析
# ---------------------------------------------------------------------------


def read_active() -> str | None:
    """读当前 cfid；文件缺失或内容为空返回 None。"""
    path = active_file()
    if not path.is_file():
        return None
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        logger.warning(f"读取 {path} 失败：{exc}")
        return None
    return value or None


def active_cfid() -> str:
    """当前 cfid（带完整回退链）：

    1. `active` 缺失 / 空 → 播种 `normalconfig`；
    2. 含非法字符 → error + 回退 `normalconfig`；
    3. 指向不存在的档 → warning + 回退 `normalconfig`。
    """
    value = read_active()
    if value is None:
        ensure_default_profile()
        return DEFAULT_CFID
    if not valid_cfid(value):
        logger.error(f"配置档 id 非法（{value!r}）：只允许小写字母 / 数字 / - / _，1..32 位")
        return DEFAULT_CFID
    if not profile_dir(value).is_dir():
        logger.warning(f"active 指向的配置档不存在（{value}），回退 {DEFAULT_CFID}")
        return DEFAULT_CFID
    return value


def write_active(cfid: str) -> None:
    """写 `active`（原子写，单行 + 换行）。"""
    if not valid_cfid(cfid):
        raise ProfileError(f"配置档 id 非法：{cfid!r}")
    path = active_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(cfid + "\n", encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# 管理动作
# ---------------------------------------------------------------------------


def list_profiles() -> list[ProfileInfo]:
    """列出全部配置档（默认档在前，其余按名字排序）。"""
    root = config_root()
    if not root.is_dir():
        return []
    active = active_cfid()
    found: list[ProfileInfo] = []
    for entry in root.iterdir():
        if not entry.is_dir() or not valid_cfid(entry.name):
            continue
        found.append(
            ProfileInfo(
                cfid=entry.name,
                path=entry,
                is_active=entry.name == active,
                is_default=entry.name == DEFAULT_CFID,
            )
        )
    return sorted(found, key=lambda info: (not info.is_default, info.cfid))


def ensure_default_profile() -> list[str]:
    """确保默认档存在并播种随档种子；返回本次新建的文件名。"""
    return _seed_profile(DEFAULT_CFID)


def create_profile(cfid: str) -> ProfileInfo:
    """新建一个配置档（以种子默认值新建，不复制当前档）。"""
    if not valid_cfid(cfid):
        raise ProfileError(f"配置档 id 非法：{cfid!r}（只允许小写字母 / 数字 / - / _，1..32 位）")
    target = profile_dir(cfid)
    if target.exists():
        raise ProfileError(f"配置档已存在：{cfid}")
    _seed_profile(cfid)
    logger.info(f"已新建配置档 {cfid}（{target}）")
    return ProfileInfo(cfid=cfid, path=target, is_active=False, is_default=False)


def use_profile(cfid: str) -> None:
    """切换到指定配置档。"""
    if not valid_cfid(cfid):
        raise ProfileError(f"配置档 id 非法：{cfid!r}")
    if not profile_dir(cfid).is_dir():
        raise ProfileError(f"配置档不存在：{cfid}")
    write_active(cfid)
    logger.info(f"已切换配置档：{cfid}（重启后生效）")


def rename_profile(old: str, new: str) -> None:
    """重命名配置档（同步 `active`）。"""
    if old == DEFAULT_CFID:
        raise ProfileError(f"默认配置档 {DEFAULT_CFID} 的 id 不可改")
    if not valid_cfid(new):
        raise ProfileError(f"配置档 id 非法：{new!r}")
    if not profile_dir(old).is_dir():
        raise ProfileError(f"配置档不存在：{old}")
    if profile_dir(new).exists():
        raise ProfileError(f"目标配置档已存在：{new}")
    profile_dir(old).rename(profile_dir(new))
    if read_active() == old:
        write_active(new)
    logger.info(f"配置档已重命名：{old} → {new}")


def remove_profile(cfid: str) -> None:
    """删除配置档（默认档与当前档不可删）。"""
    if cfid == DEFAULT_CFID:
        raise ProfileError(f"默认配置档 {DEFAULT_CFID} 不可删除")
    if read_active() == cfid:
        raise ProfileError(f"当前配置档 {cfid} 不可删除：先切换到别的档")
    target = profile_dir(cfid)
    if not target.is_dir():
        raise ProfileError(f"配置档不存在：{cfid}")
    shutil.rmtree(target)
    logger.info(f"已删除配置档 {cfid}（不自动备份，删前请自行确认）")


# ---------------------------------------------------------------------------
# 播种
# ---------------------------------------------------------------------------


def _seed_profile(cfid: str) -> list[str]:
    """把随档种子播种到 `<config>/<cfid>/`（只补缺失，不覆盖）。"""
    created: list[str] = []
    target_dir = profile_dir(cfid)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning(f"配置档目录创建失败（{target_dir}）：{exc}")
        return created

    for filename in PROFILE_FILES:
        seed = paths.seed_config_file(filename)
        if seed is None:
            continue
        target = target_dir / filename
        if target.exists():
            continue
        try:
            target.write_bytes(seed.read_bytes())
        except OSError as exc:
            logger.warning(f"播种配置失败（{cfid}/{filename}）：{exc}")
            continue
        created.append(f"{cfid}/{filename}")
    return created


def seed_global(*, created: list[str]) -> None:
    """把全局种子播种到 `<config>/` 根（只补缺失，不覆盖）。"""
    root = config_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning(f"配置目录创建失败（{root}）：{exc}")
        return
    for filename in GLOBAL_FILES:
        seed = paths.seed_config_file(filename)
        if seed is None:
            continue
        target = root / filename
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


def warn_legacy_layout() -> None:
    """旧平铺结构检测：v1.0.0 前不保证迁移，只提示可手动删除。"""
    root = config_root()
    if not root.is_dir():
        return
    stale = [
        name
        for name in PROFILE_FILES
        if (root / name).is_file() and not (profile_dir(DEFAULT_CFID) / name).exists()
    ]
    if stale:
        logger.warning(
            "检测到旧的平铺配置（{}）：v1.0.0 前不保证配置迁移，这些文件已不再生效，"
            "确认无用后可手动删除".format(", ".join(stale))
        )


__all__ = [
    "ACTIVE_FILE",
    "DEFAULT_CFID",
    "GLOBAL_FILES",
    "PROFILE_FILES",
    "ProfileError",
    "ProfileInfo",
    "active_cfid",
    "active_file",
    "config_root",
    "create_profile",
    "ensure_default_profile",
    "is_global_file",
    "is_profile_file",
    "list_profiles",
    "profile_dir",
    "read_active",
    "remove_profile",
    "rename_profile",
    "seed_global",
    "use_profile",
    "valid_cfid",
    "warn_legacy_layout",
    "write_active",
]
