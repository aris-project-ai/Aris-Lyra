# S13 打包与分发

> 状态：规划中（命名 / 布局 / uv 来源 / 首启流程已定；等 S11 后端与 S12 WebUI 收口完成后开工）
> 代码入口：`packaging/`（新建）、`.github/workflows/`
> 事实查看：`aris info`、`aris components list`、`aris doctor`
> 上游契约：`v1.0.0-plan.md` §4.15（打包与分发）、§3.8（外部组件清单）、§9（版本与渠道）

## 1. 一句话

把**后端 + WebUI 静态产物**打成一个 Arch 包、一个 deb 和一份 Gentoo ebuild，走**运行时 uv**（M1）：
包内不带 Python 与业务依赖，首启由 uv 在 `<data>/runtime/` 建环境。
打包**不解决**任何运行时问题——它只是把「`git clone` + `uv sync`」换成「装包 + 首启」。
桌面 GUI 已移出 Aris-Lyra 本体（独立项目 / 外部 webview 客户端），不在本批打包范围。

## 2. 出口条件（DoD）

| # | 验收 | 判据 |
|---|---|---|
| 1 | Arch 包真机装得上、起得来 | `pacman -U` 后 `arisl serve` 正常，`arisl doctor` 全绿 |
| 2 | deb 在 Debian 13 容器里装得上、起得来 | `dpkg -i` 后 `arisl serve` 正常 |
| 3 | 首启不污染 `$HOME` | 装完首次运行后 `~/.local/share/uv`、`~/.cache/uv` **不存在** |
| 4 | 已同步时首启快 | 同版本重装、或只改文档的小版本升级后，热缓存下 `time arisl --version` < 1 s |
| 5 | 离线失败可读 | 断网首启给出「需要联网下载运行时」的明确提示与镜像开关，不是 traceback |
| 6 | 卸载干净 | `/usr/share/aris-lyra`、`/usr/lib/aris-lyra`、`/usr/bin/arisl` 全没了；`<data>` 保留 |
| 7 | CD 跑通 | tag 触发 → 两个包 + `SHA256SUMS` 挂到 Release |
| 8 | Gentoo ebuild 静态校验 | `pkgcheck scan` + `ebuild … manifest` / `--pretend` 无报错；**不做真机 `emerge`**，Release 说明标注「未经真机安装验证」 |

## 3. 命名与产物

| 东西 | 值 | 备注 |
|---|---|---|
| 包名（Arch / deb） | `aris-lyra` | PyPI / AUR 查询未见占用；Arch 官方 / Debian 未验证 |
| PATH 命令 | `arisl`（后端 / 启动器） | `aris` 已被 GNU Aris 占用，不能上 PATH |
| venv 内入口 | `aris`（`[project.scripts]`） | 只在 `<data>/runtime/venv/bin/` 里，不外露 |
| 产物 | `.pkg.tar.zst`、`.deb`、`SHA256SUMS` | 源码 tarball 由 GitHub 自动附 |
| Gentoo atom | `sci-ml/aris-lyra` | 先例：主树 `sci-ml/ollama`、GURU `sci-ml/aichat`；`net-im` 是 IM 本体 / 桥接，不适用 |

- **分发口径（2026-11-13 定）**：GitHub Releases 是唯一真相源；**进源只走 AUR**（`aris-lyra` 源码包）。
  Gentoo ebuild 只放仓库内单包目录、用户复制进本地 overlay；deb 只挂 Release。
  **GURU 等第二个维护者 / 贡献者再提**，Debian / Ubuntu 不建 apt 仓库（v1.x 有需求再上 OBS）。

- **`arisl` 只是壳**：找 uv → 建/校验环境 → `exec` venv 里的 `aris`。
- **`arisl` 命名规则（2026-11-06 定，硬性）**：`arisl` **只**用于「以包形式安装的 Aris Lyra」；
  源码树、开发、CI、绝大多数文档一律写 `aris`。任何地方出现 `arisl`，都必须能明确回答
  「此处指的是安装包环境」。
- 平台：v1.0 只出 **x86_64 Linux**（Arch + Debian 13 + Gentoo）。AppImage / Windows / aarch64 归 v1.1。

## 4. 安装布局

| 路径 | 内容 | 归属 |
|---|---|---|
| `/usr/share/aris-lyra/` | 源码、`pyproject.toml`、`uv.lock`、`.python-version`、`COPYING` | 只读、架构无关 |
| `/usr/lib/aris-lyra/uv` | deb 内置的 uv（Arch 不装，走系统包） | 架构相关 |
| `/usr/bin/arisl` | 启动器（脚本） | 安装包提供 |
| `/usr/share/doc/aris-lyra/copyright` | 许可证（本体的 AGPL 全文 + uv 的 MIT / Apache-2.0） | deb 必需；Arch 放 `/usr/share/licenses/aris-lyra/` |

- 不打包：`.venv/`、`<data>/`、`tests/`、`docs/`、`packaging/`。
- 运行时环境与用户数据都在 `<data>/`（默认位置由 `infra/paths.py` 决定），包本身**不写**用户目录。

## 4.1 外部组件的分发（PG / pgvector / micromamba）

> 2026-12-08 记录：这是**发布前必须定**的一件事，不是细节。

**现状**：`infra/components.py` 里 `postgresql` / `postgresql-devel` 走 conda-forge 二进制，
而 **pgvector 由 `bootstrap.install_pgvector_from_source()` 从源码编译**（conda-forge 的 pgvector
最高到 0.8.6，libpq 约束 `<19.0a0` 直接排除 PG 19）。项目钉的是 **pgvector 1.0.0**：
上游在 0.8.7 之后直接发了 1.0.0，conda-forge 两个都没打包。

**问题**：源码编译要求用户机器有 `git` / `make` / `gcc`——**对普通用户不可接受**。
打包出的发行包不该假设用户会装编译器。

**三个候选，S13 开工时定**：

| 方案 | 做法 | 代价 |
|---|---|---|
| **A. 我们构建、作为 `Archive` 分发** | 各平台编好 `vector.so` + `vector--*.sql` + `vector.control`，打 tar.gz 挂 Release，走与 micromamba 同一套 sha256 校验 | 要自己维护构建产物（每个 PG 主版本 × 每个架构一份）；用户零依赖 |
| **B. 等 conda-forge 发布对应版本** | 把 pgvector 改回 `CondaPackage` | 不确定什么时候有；可能卡发布 |
| **C. 要求系统装 gcc** | 保持现状 | 对普通用户不可接受 |

**决策规则（2026-12-08 定）**：**优先 B**——S13 开工时先查 conda-forge；
**到那时还没有就上 A**。C 只在开发树里保留（`aris db init` 的兜底路径）。

**复查（2026-12-26）**：conda-forge 仍是 0.8.6，0.8.7 与 1.0.0 都没打包；上游源码已到 1.0.x。
方案 B 能等到的大概率是 1.0.x 而不是 0.8.7。项目已把版本钉升到 **1.0.0**（开发者拍板）：
源码编译、全量测试、升级前建的 HNSW 索引在 1.0.0 下检索，都验证通过。
版本钉变更后的自动升级路径已落地（实例停着时下次启动重编译并 `ALTER EXTENSION vector UPDATE`；
实例在跑则拒绝启动、提示先停库）。**S13 无论选 A 还是 B，这条路都保留**——它管的是
「已有环境跟上版本钉」，与产物从哪来无关。

**选 A 时的落地要点**：

- 产物命名带 PG 主版本与架构：`pgvector-1.0.0-pg19-linux-64.tar.gz`；
- 组件清单里每个 `(PG 主版本, 平台)` 组合一条，`sha256` 逐条给；
- 升级 PG 主版本时**必须同步发布对应 pgvector 产物**，否则用户装完起不来；
  换 pgvector 版本同理，用户侧走上面的自动升级路径（换产物 + `ALTER EXTENSION`）；
- CI 里加一步「产物可用性检查」：下载 → 解包 → `CREATE EXTENSION vector` → 查 `extversion`。

**为何不能忽略**：需要 PG 时（`startup_mode = always` / `on_demand` 命中消费者 / `lazy` 首次使用，
或手动 `aris db init`）由它获取便携 PG，这一步失败 = 依赖 PG 的功能完全跑不起来；
无消费者的 `on_demand` / `lazy` 首启不触发下载。所以它不是打包细节，而是可用性底线。

---

## 5. 首启流程（`/usr/bin/arisl`）

```sh
# 1) 定位 uv：包内优先，其次 PATH
UV="${ARIS_BUNDLED_UV:-/usr/lib/aris-lyra/uv}"
[ -x "$UV" ] || UV="$(command -v uv)" || { echo "缺少 uv" >&2; exit 1; }

# 2) 环境全部收进 <data>
export UV_PROJECT_ENVIRONMENT="<data>/runtime/venv"
export UV_PYTHON_INSTALL_DIR="<data>/runtime/python"
export UV_CACHE_DIR="<data>/runtime/uv-cache"

# 3) 解释器：只认 .python-version
PYVER="$(cat /usr/share/aris-lyra/.python-version)"
"$UV" python find "$PYVER" >/dev/null 2>&1 || "$UV" python install "$PYVER" || exit 1

# 4) 同步（可选组从 groups 文件读；已同步时约 30 ms）
GROUPS=""
if [ -f "<data>/runtime/groups" ]; then
  while IFS= read -r group; do
    [ -n "$group" ] && GROUPS="$GROUPS --group $group"
  done < "<data>/runtime/groups"
fi
# shellcheck disable=SC2086
"$UV" sync --frozen --no-default-groups $GROUPS --project /usr/share/aris-lyra || exit 1

# 5) exec 运行时（不再触发 sync）
exec "<data>/runtime/venv/bin/aris" "$@"
```

- **`<data>` 的解析要复用 `infra/paths.py` 的规则**（`ARIS_DATA_DIR` > 开发树 `./data` > 默认目录），
  启动器只做一次字符串拼接，不重写逻辑。
- **解释器只认 `.python-version`**：`requires-python` 是「允许范围」，不是「装哪个」。
- **`--no-default-groups`**：`dev` / `embedding` 都不装；本地 embedding 由用户开启时把 `embedding`
  写进 `<data>/runtime/groups`，下次启动由脚本追加 `--group embedding`（同一个 venv，
  项目目录只读不影响）。`uv sync` 默认 exact，**每次都必须把可选组传全**，否则会被当成多余包删掉。
- **不做版本戳**（2026-11-13 定稿）：每次启动交给 `uv python find/install` + `uv sync --frozen` 判定。
  已同步时实测约 30 ms（`Checked 121 packages in 1ms`）；好处是 venv 被删、包装到一半、依赖变了
  都能自愈，不需要维护「stamp 说已同步、实际缺包」的失效规则。首次启动与升级后仍然需要联网装包。
- **失败处理**：

  | 情况 | 表现 |
  |---|---|
  | 无网络 / 镜像不通 | 打印「首次运行需要联网下载 Python 与依赖」+ 可用的镜像环境变量（`UV_DEFAULT_INDEX` / `UV_PYTHON_INSTALL_MIRROR`）+ 原始错误末行 |
  | 磁盘不足 | 明确报「`<data>/runtime` 需要约 300 MB」 |
  | uv 版本过旧 | 报版本并提示升级；deb 内置的那份不存在此问题 |
  | venv 被删 / 包不完整 | `uv sync` 自动重建 / 补齐，不需要额外判断 |

**首启下载清单**

| 项 | 时机 | 大小（实测） |
|---|---|---|
| uv | 安装包（deb 内置；Arch 走系统包；Gentoo 用系统包） | 16 MB 压缩 |
| CPython（python-build-standalone） | `arisl` 启动器首启，**不一定下** | 73 MB |
| 基础依赖（`--no-default-groups`） | `arisl` 启动器首启 | 装好 129 MB（含工程本体） |
| 便携 PG + pgvector | 命中 PG 消费者时 `aris serve` 启动 / lazy 首次使用（或 `aris db init`） | 约 40 MB |
| 本地 embedding（torch / openvino + 模型） | 用户选「本地」时 | 1.5 GB+ |

- **Python 不一定下**：uv 默认 `python-preference = "managed"`（优先托管版），所以 Arch / deb
  默认会下 73 MB；Gentoo 的 `uv.toml` 设 `system`，用户 `emerge dev-lang/python:<版本>` 后就用系统的。
  deb 13 的系统 Python 不够新，必须下。
- 缓存统一指 `<data>/.uv-cache`；重装 / 重同步不重复下载，除非清 `<data>/`。
- 「本地 embedding 运行时未安装」不能裸抛 `ImportError`：`aris doctor` 要能检出、
  设置页给「安装本地模型运行时」、CLI 给对等命令（内部执行 `uv sync --frozen --group embedding`）。

## 6. Arch 包（`packaging/PKGBUILD`）

- `pkgname=aris-lyra`、`arch=('x86_64')`、`license=('AGPL-3.0-or-later')`
- `depends=('uv')` — `uv` 用系统包（`extra` 0.13.7）。
- **当前不需要 Node**：WebUI 的前端资源是 vendored 静态文件；
  如果将来引入 `webui/` 工作区，再补 `nodejs` / `pnpm`。
- `package()`：
  - `/usr/share/aris-lyra/` 放源码 + `uv.lock` + `.python-version` + `COPYING`；
  - `/usr/bin/arisl`（启动器）；
  - `/usr/share/licenses/aris-lyra/`。
- **实测验证**：`makepkg -s --noconfirm` 后 `pacman -U`，跑 DoD 1 / 3 / 4 / 6。

## 7. deb（`packaging/debian/`）

- 控制字段：`Package: aris-lyra`、`Architecture: amd64`。
- **内置 uv** 到 `/usr/lib/aris-lyra/uv`：Debian 没有 uv 二进制包
  （sid 只有源码包，且只产 `python3-uv-build`）。版本与 sha256 记进 `infra/components.py`。
- `/usr/share/doc/aris-lyra/copyright` 必须含：本体的 AGPL-3.0-or-later 全文 +
  uv 的 `LICENSE-MIT` 与 `LICENSE-APACHE` 全文（双许可，非 GPL，可随 AGPL 本体分发）。
- 用 `dpkg-deb --build` 直接打，不引入 debhelper 全流程（v1 手写；字段少、可控）。

## 7b. Gentoo ebuild（`packaging/gentoo/`）

- 仓库只放**单包 ebuild 目录** `packaging/gentoo/sci-ml/aris-lyra/`：`aris-lyra-<version>.ebuild`
  + `metadata.xml` + `Manifest`；**不维护完整 overlay**，用户复制进本地 overlay 后 `emerge`。
- **不内置 uv**：`RDEPEND="dev-python/uv"`（主树已有 0.13.x）。源码放 `/usr/share/aris-lyra/`。
- **首启不能依赖 uv 自动下 Python**：`dev-python/uv` 写的 `/etc/xdg/uv/uv.toml` 默认
  `python-downloads = "manual"`；wrapper 必须显式 `uv python find 3.15`，找不到再 `uv python install 3.15`，
  失败提示 `emerge dev-lang/python:3.15`。
- **只做静态校验**（`pkgcheck scan`、`ebuild … manifest`、`--pretend`），**不做真机 `emerge` 验证**；
  ebuild 注释与 Release 说明都标注「未经真机安装验证」。
- **不进 GURU**：等出现第二个维护者 / 贡献者再提；主树要 Gentoo dev 担保，不作为 v1 目标。

## 8. CI 与发版

| tag | 触发 | 产物 |
|---|---|---|
| `alpha-v*`（develop） | smoke（`import aris`、`aris --version`、`aris serve --dry-run`） | **不产包** |
| `beta-v*` | 全量测试（含 PG + embedding）→ 打包 | Release 标 **prerelease** |
| `v*` | 同上 | 正式 Release |

- 构建环境：Arch 用 `archlinux:base-devel` 容器跑 `makepkg`；deb 用 `debian:trixie` 容器；
  Gentoo 只跑 `pkgcheck scan` + manifest / 语法静态校验，**不做真机 `emerge`**。
- 产物命名：`aris-lyra-<version>-1-x86_64.pkg.tar.zst`、`aris-lyra_<version>_amd64.deb`；
  另出 `SHA256SUMS`。AUR 的 `PKGBUILD` 同步更新（源指向 Release tarball），ebuild 随仓库发布。
- 版本号唯一源仍是 `src/aris/__init__.py`，包版本由脚本读取，不手抄。

## 9. 验证清单（开工时逐条勾）

- [ ] `makepkg` 产出的包 `pacman -Ql` 无 `.venv` / `<data>/` / `tests/`
- [ ] 全新用户（无 `~/.local/share/uv`）首启能起来，且该目录仍不存在
- [ ] 断网首启的报错文案可读（不是 traceback）
- [ ] 重装同版本后首启 < 5 s
- [ ] 卸载后残留只剩 `<data>/`
- [ ] deb 在 `debian:trixie` 容器里 `dpkg -i` 无缺依赖
- [ ] ebuild 过 `pkgcheck scan`，`Manifest` 可生成（不要求真机 `emerge`）

## 10. 风险与待定

- **主进程 Python 3.15 的依赖边界**：`onnxruntime` / `openvino` 没有 cp315 wheel，embedding 已改走
  独立 worker（3.13），不再阻塞主进程升级；新增依赖前先确认有 cp315 或 abi3 wheel（见 §4.15 / §4.29）。
- **每次启动的同步检查**：热缓存实测约 30 ms（`Checked 121 packages in 1ms`）；首次启动与升级后
  需要联网并可能装包。不做版本戳，避免「stamp 说已同步、实际 venv 缺包」的假阴性。

## 契约正文（自 `v1.0.0-plan.md` §4.15 搬入，按 GUI 移出结论更新）

**结论**：打包走**运行时 uv**（包内不带 Python 与业务依赖）；交付物是后端 + WebUI，单命令 `arisl`。
命名 / 布局 / 启动器 / 分发配方的施工细节全部在 `docs/process/v1/S13-packaging.md`，这里只记决策与边界。

**形态**：同一安装包只含一个程序——
- `arisl`：后端 + WebUI（Python，可独立运行）。
桌面 GUI 已移出 Aris-Lyra 本体（独立项目 / 外部 webview 客户端），本包不包含 `arisl-gui`、`.desktop` 与桌面图标。

**打包路线 = 运行时 uv（2026-11-01 定 M1，2026-11-06 复核）**：包只装项目源码 + `uv.lock`
+ 启动器，Python 解释器与依赖由 uv 在运行期装进 `<data>/runtime/`；保持「clone 即可运行」
与安装版同一条路径。**v1.0 目标 Python 3.14**（§4.29；embedding 因此走独立 worker）。
不做版本戳，每次启动交给 `uv sync --frozen` 判定（S13 §5）。

**平台与分发（2026-11-13 定）**：
- v1.0 只出 **x86_64 Linux**：Arch 包 + deb + Gentoo ebuild；AppImage / Windows / aarch64 归 v1.1+。
- **GitHub Releases 是唯一真相源**，不自建二进制仓库；**进源只走 AUR**（`aris-lyra`），
  Gentoo 只放单包 ebuild 目录（用户复制进本地 overlay），deb 只挂 Release；Flatpak 不做。
- **Gentoo 不做真机 `emerge` 验证**：只做 `pkgcheck scan` / manifest / `--pretend` 静态校验，
  发布说明标注「未经真机安装验证」；**S13 期间评估将软件包推向 Gentoo 官方源**
- **S13 评估将软件包推向独立维护源（如 GURU）或 Gentoo 官方源**（提交门槛与维护要求——开发者 2026-12-04 提出考虑）。
  （GURU / ::gentoo 的提交门槛与维护要求，开发者 2026-12-04 提出考虑）。

**命名**：包名 `aris-lyra`，PATH 命令 `arisl`（`aris` 被 GNU Aris 占用），venv 内入口仍是 `aris`。
`arisl` 只用于「以包形式安装」的语境，源码 / 开发 / CI / 绝大多数文档一律写 `aris`。

**不做**：Windows / AppImage / aarch64（v1.1）；桌面 GUI（移出本体，独立项目）。
