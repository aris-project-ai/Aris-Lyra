"""外部组件清单：运行期要下载 / 安装到 ``<data>/`` 的第三方产物，一处给出版本与校验值。

定位（2026-11-06 定，见 `docs/process/v1.0.0-plan.md` §3.8）：

- **代码事实，不是配置**：不进设置页、不随配置档；升级 = 改这里 + 发版。
- **只收运行期真的要获取的东西**：便携 PostgreSQL、pgvector、micromamba、embedding 模型。
  uv 是打包时的构建工具（deb 里随包分发），运行期一次都不用，故**不收**——它归 S13 打包脚本。
- **缺校验即失败**：可下载条目的 ``sha256`` 缺失或对不上时抛 :class:`ComponentsError`，
  不允许「跳过校验继续装」。
- **用户只能换下载地址**：镜像覆盖读 ``<data>/config/store.toml`` 的 ``[mirror]``，
  只替换 URL，``sha256`` 永远取本模块；镜像必须是字节一致的副本。

本模块**不 import 业务模块**（``infra`` 的边界），因此不自己读配置：镜像表由调用方传入。
"""

from __future__ import annotations

import platform as _platform
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

# 当前只承诺 Linux 两个架构；其它平台明确报错，不做猜测映射
type Platform = Literal["linux-64", "linux-aarch64"]

SUPPORTED_PLATFORMS: tuple[Platform, ...] = ("linux-64", "linux-aarch64")


class ComponentsError(RuntimeError):
    """外部组件清单相关错误（平台不支持 / 缺校验 / 条目不存在 / 镜像非法）。"""


def platform_key() -> Platform:
    """``sys.platform`` + CPU 架构归一成本清单使用的平台键。

    只认 Linux；``libc`` 差异（glibc / musl）不在这里区分——当前不发布 musl 产物。
    """
    if sys.platform != "linux":
        raise ComponentsError(f"暂不支持的平台：{sys.platform}（当前只支持 Linux）")
    machine = _platform.machine().lower()
    if machine in {"x86_64", "amd64"}:
        return "linux-64"
    if machine in {"aarch64", "arm64"}:
        return "linux-aarch64"
    raise ComponentsError(f"暂不支持的 CPU 架构：{machine}（当前只支持 x86_64 / aarch64）")


@dataclass(frozen=True, slots=True)
class Archive:
    """直接下载的单个文件；每个受支持平台都必须给出文件名与 sha256。"""

    id: str
    version: str
    base_url: str  # 官方下载前缀，最终 URL = base_url + "/" + files[platform]
    files: Mapping[Platform, str]  # 平台 → 官方文件名（镜像目录同样按这个拼）
    sha256: Mapping[Platform, str]

    def url(self, platform: Platform) -> str:
        """某平台的官方下载地址。"""
        filename = self.files.get(platform, "").strip()
        if not filename:
            raise ComponentsError(f"组件 {self.id} 没有 {platform} 的产物")
        return f"{self.base_url.rstrip('/')}/{filename}"


@dataclass(frozen=True, slots=True)
class CondaPackage:
    """交给 conda 求解的包：精确版本，完整性由 conda 的 repodata 负责。"""

    id: str
    version: str
    channel: str


@dataclass(frozen=True, slots=True)
class Model:
    """Hugging Face 模型：用 commit 锁死，不跟 ``main`` 或 tag。"""

    id: str
    repo: str
    revision: str
    dimension: int
    license: str


type Component = Archive | CondaPackage | Model


# ---------------------------------------------------------------------------
# 清单本体
#
# **PostgreSQL 19 + pgvector 0.8.7（2026-12-08 定）**。
#
# 为什么是这两个数字：
#
# - conda-forge 上 pgvector 最高只到 0.8.6，而 0.8.6 的 libpq 约束是
#   `>=18.6,<19.0a0`——**明确排除 PG 19**。想在 19 上用 pgvector，只能自己编译。
# - 0.8.7 相对 0.8.6 修的是 IVFFlat 的 buffer overflow；我们用 HNSW，碰不到，
#   但既然要自编译，直接用最新版没有额外代价。
#
# 当前状态（重要）：
#
# - `PGVECTOR.version = "0.8.7"` **conda-forge 上还不存在**。本地是手工 `make install`
#   到 `<data>/pg` 的（`PG_CONFIG=data/pg/bin/pg_config make CC=gcc with_llvm=no`）。
# - `ensure_pg_env()` 见到 `<prefix>/bin/postgres` 存在就跳过 conda 安装，所以本地能跑；
#   **但全新机器 bootstap 会在这一步失败**（conda 解不出 pgvector=0.8.7）。
# - **v1.0.0 正式发布前必须确认 conda-forge 已发布 pgvector 0.8.7**，否则新用户装不起来。
#   等它发布后这里不用改代码，重新 `aris db init` 即可。
# - 自编译需要的 `postgresql-devel`（头文件）在 conda-forge 上有 19 版，已装进 `<data>/pg`。
#
# 编译踩过的两个坑（换机重装时还会遇到）：
#
# 1. PGXS 里写死了 conda 的交叉编译器名 `x86_64-conda-linux-gnu-cc`，系统上没有；
#    必须显式 `make CC=gcc`。
# 2. 系统 glibc 删了 `xlocale.h`，而 PG 的 `c.h` 还在 include 它；
#    需要一个只含 `#include <locale.h>` 的 shim 目录，用 `CFLAGS=-I<shim>` 传进去。
#    另外要 `with_llvm=no`（conda 包的 PG 带 JIT bitcode 目标，但没带 clang）。
# ---------------------------------------------------------------------------

POSTGRESQL = CondaPackage(id="postgresql", version="19", channel="conda-forge")
# 服务端头文件（编译扩展必需）。conda 的 postgresql 包从 19 起拆分了，
# 头文件搬到 postgresql-devel；不加这个，`make` 会报 `postgres.h: No such file`。
PG_DEVEL = CondaPackage(id="postgresql-devel", version="19", channel="conda-forge")
# pgvector 不进 conda 依赖，由 bootstrap.install_pgvector_from_source() 源码编译。
# 分发决策见 `docs/process/v1/S13-packaging.md` §4.1（2026-12-08 定）：
# **优先等 conda-forge 发布对应版本（改回纯 CondaPackage），到 S13 开工时还没有**
# **就由我们自己构建各平台产物、作为 Archive 组件分发**（与 micromamba 同一套 sha256 校验）。
# 现在这套源码编译是开发期的过渡路径，**不是给普通用户的方案**——用户机器不该要 gcc。
#
# 宗旨（开发者 2026-12-08）：**运行时不改代码**。用户拿到包就能跑，
# 不该出现「你自己改个版本号 / 自己编译一下」这种要求。
PGVECTOR = CondaPackage(id="pgvector", version="0.8.7", channel="conda-forge")

_MICROMAMBA_VERSION = "2.9.0-0"
_MICROMAMBA_BASE = (
    f"https://github.com/mamba-org/micromamba-releases/releases/download/{_MICROMAMBA_VERSION}"
)

MICROMAMBA = Archive(
    id="micromamba",
    version=_MICROMAMBA_VERSION,
    base_url=_MICROMAMBA_BASE,
    files={p: f"micromamba-{p}" for p in SUPPORTED_PLATFORMS},
    sha256={
        "linux-64": "366cd9cd8be14df1ab8ed50352a82111082a36686b2d389fdb79a92c3fafb3e3",
        "linux-aarch64": "9f93b974adcb4d166996af969b6cd371287d1a3e52733704727884d9b74cb7a7",
    },
)

BEKKO_A25M = Model(
    id="bekko-a25m",
    repo="hotchpotch/bekko-embedding-v1-a25m",
    revision="44f0b8af0f487acd0ccf1a7cb7ae7a29a6dfc09c",
    dimension=384,
    license="MIT",
)

COMPONENTS: tuple[Component, ...] = (MICROMAMBA, POSTGRESQL, PG_DEVEL, PGVECTOR, BEKKO_A25M)


# ---------------------------------------------------------------------------
# 取用
# ---------------------------------------------------------------------------


def all_components() -> tuple[Component, ...]:
    """清单全量（按声明顺序；CLI 与测试用）。"""
    return COMPONENTS


def by_id(component_id: str) -> Component:
    """按 ``id`` 取条目；不存在时报错并列出可用 id。"""
    for component in COMPONENTS:
        if component.id == component_id:
            return component
    known = ", ".join(c.id for c in COMPONENTS)
    raise ComponentsError(f"未知的外部组件：{component_id}（可用：{known}）")


def require_sha(component: Archive, platform: Platform | None = None) -> str:
    """取某平台的 sha256；缺失 / 空串 / 非 64 位十六进制都直接报错。"""
    key = platform or platform_key()
    digest = component.sha256.get(key, "").strip().lower()
    if not digest:
        raise ComponentsError(
            f"组件 {component.id} 缺少 {key} 的 sha256——缺校验不允许安装，请先在清单里补上"
        )
    if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        raise ComponentsError(f"组件 {component.id} 的 {key} sha256 格式非法：{digest!r}")
    return digest


def resolve_url(
    component: Archive,
    platform: Platform | None = None,
    mirrors: Mapping[str, str] | None = None,
) -> str:
    """取下载地址：先查镜像覆盖，再回落到官方地址。

    镜像键（``<data>/config/store.toml`` 的 ``[mirror]``）：
    - ``"<id>"``：**镜像目录**，按当前平台自动拼上官方文件名
      （``micromamba = "https://mirror.example/releases/2.9.0-0"`` →
      ``.../2.9.0-0/micromamba-linux-64``）；
    - ``"<id>.<platform>"``：**完整 URL**，单平台精确覆盖，优先级最高。

    镜像只换地址，``sha256`` 仍取 :func:`require_sha`——镜像必须字节一致。
    """
    key = platform or platform_key()
    default = component.url(key)
    if not mirrors:
        return default

    exact_key = f"{component.id}.{key}"
    exact = mirrors.get(exact_key)
    if exact is not None:
        if not isinstance(exact, str) or not exact.strip():
            raise ComponentsError(f"镜像 {exact_key} 必须是非空 URL 字符串")
        return exact.strip()

    base = mirrors.get(component.id)
    if base is None:
        return default
    if not isinstance(base, str) or not base.strip():
        raise ComponentsError(f"镜像 {component.id} 必须是非空 URL 字符串")
    return f"{base.strip().rstrip('/')}/{component.files[key]}"


def as_dict(component: Component) -> dict[str, object]:
    """给 CLI ``--json`` 与前端用的 JSON 安全视图。"""
    if isinstance(component, Archive):
        return {
            "id": component.id,
            "kind": "archive",
            "version": component.version,
            "urls": {p: component.url(p) for p in component.files},
            "sha256": dict(component.sha256),
        }
    if isinstance(component, CondaPackage):
        return {
            "id": component.id,
            "kind": "conda",
            "version": component.version,
            "channel": component.channel,
        }
    return {
        "id": component.id,
        "kind": "model",
        "repo": component.repo,
        "revision": component.revision,
        "dimension": component.dimension,
        "license": component.license,
    }


__all__ = [
    "BEKKO_A25M",
    "COMPONENTS",
    "MICROMAMBA",
    "PGVECTOR",
    "PG_DEVEL",
    "POSTGRESQL",
    "SUPPORTED_PLATFORMS",
    "Archive",
    "Component",
    "ComponentsError",
    "CondaPackage",
    "Model",
    "Platform",
    "all_components",
    "as_dict",
    "by_id",
    "platform_key",
    "require_sha",
    "resolve_url",
]
