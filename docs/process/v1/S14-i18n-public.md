# S14 i18n 收口 + 公开 + 正式发布

> 状态：未开工（契约正文已就位；施工任务待开工前重写）
> 代码入口：`src/aris/locales/`、`CHANGELOG.md`、`.github/workflows/`
> 事实查看：`aris config show`、`bash scripts/release-check.sh`

## 1. 一句话

v1.0.0 的最后一站：CLI 中英切换走查、宣传与彩蛋、`v1.0.0` 正式发布（PR 流程）。

## 2. 契约正文（自 `v1.0.0-plan.md` 搬入，一字未改）

### §4.25 版本检测与更新提示

**范围**：v1.0 只做**检测 + 提示**，不下载、不安装（下载安装类自动更新留 v1.x，§4.15）。

**查什么**：

- 只查**正式版**：`GET https://api.github.com/repos/<owner>/<repo>/releases/latest`。GitHub 官方契约
  （2026-11-13 核实）：返回最近一次**非 draft、非 prerelease** 的发布，按 `created_at` 排序
  （那是发布所指向提交的日期，不是发布时间）。beta / alpha 因此天然被排除，不需要自己筛 `prerelease`。
- **不查 beta / alpha**：数字线唯一（AGENTS §9），beta / alpha 用户的版本号只会更高，不会误报；
  develop 上的 alpha 只有 tag、没有 GitHub Release，也没有可查对象。
- 仓库地址直接用 `infra/branding.GITHUB_URL`（一个事实一处），**不单设可配键**；v1.x 出现镜像需求再加。
- 请求**不带 token、不带 query 参数、不带任何用户标识**，走 `core.call("http.request")`（默认 UA）。
  GitHub 要求 `User-Agent`（无 UA 会被拒），未鉴权限 **60 次/小时/IP**——我们的频率
  （启动一次 + 每 24 h 一次）远低于此。

**看得见的形态**（没有顶栏，见 §4.1）：

- **侧栏品牌区**一行 `vX.Y.Z`（品牌名下方）。点它进关于页；有新版本时这行变成「新版本 vY.Y.Y ↗」，
  点击同样进关于页。侧栏折叠成图标轨（约 56 px）时**隐藏这一行**，放不下。
- **关于页**（§4.23）：一行版本信息 = 左「当前 vX.Y.Z」+ 右状态（已是最新 / 新版本 vY.Y.Y /
  未检查 / 上次检查失败 + 时间）。**点这一行就是手动检查**（就地 spinner，结果替换该行），
  不另设按钮——照常见软件「点版本号查更新」的习惯（开发者 2026-11-13 定）。
  有更新时该行旁边给「发布页」外链与「不再提示此版本」。
- **CLI 不加入口**（2026-11-13 定）：源码用户自己 `git pull`，包管理器用户自己升级，
  不为「查版本」新增子命令。这是「CLI 能力 ≥ 前端」（§4.1）的**明示例外**，与「改配置直接 vim」同类。

**模式**（`<data>/config/update.toml`，进 §3.3 配置项元数据，设置页可改）：

| 键 | 默认 | 说明 |
|---|---|---|
| `mode` | `auto` | `auto` = 启动查一次 + 过期后复查；`manual` = 只靠手动点；`off` = 完全不查（手动也不给），只显示版本号 |
| `interval_hours` | `24` | `auto` 下的复查间隔；`0` = 只在启动查一次 |

- `off` 时侧栏与关于页只显示静态版本号（不可点），不出现检查状态；要恢复检查改回 `auto` / `manual`。

- 取三值即可，不照抄 VS Code 的四值（它的 `start` 我们 `auto` 已含）。参照：VS Code 的
  `update.mode` = `default | start | manual | none`（官方 `UpdateMode` 策略，2026-11-13 查证），
  说明「可关 + 多档」是同类软件的常规做法。

**时机与超时**：

- `serve` 启动后在**后台线程**查一次（不阻塞启动、不进步骤顺序）；`mode=auto` 且距上次检查超过
  `interval_hours` 时，任意 WebUI 页面渲染顺手补一次——**不设常驻定时器**，没人开页面就不查。
- 单次超时 **10 s**，失败间隔 5 s **重试一次**（最多两次），再失败就放掉、下个窗口再来。
  国内直连 GitHub 不稳，3 s 太短（开发者 2026-11-13 定）。
- 手动检查：单次 10 s、**不重试**（用户可再点）。
- 同一进程内同时只允许一个检查在跑（锁 + 进行中标记），避免并发渲染触发多次请求。

**状态** `<data>/state/update.json`（缓存与偏好，**不进配置档**）：
`last_check_at`（epoch 秒，成功与失败都更新，避免离线时每次启动都打）/ `latest_version` /
`latest_url` / `dismissed_version`。

**比较与判定**：

- tag 去掉前缀 `v` 后按 `.` 切数字元组比较（支持 `X.Y.Z` / `X.Y.Z.W`，短的补 0）；
  解析不出来就静默跳过，不提示「有更新」。
- **发行包判定**：代码路径以 `/usr/lib/aris-project/` 或 `/usr/share/aris-project/` 开头 → 视为包安装，
  提示文案换成「请用包管理器升级」，不出现「下载」字样（Release 链接照给）。
- `dismissed_version` 命中时侧栏不再提示，关于页仍显示事实；发新版自动失效。

**失败一律静默**：离线 / DNS / 超时 / 限流 / JSON 变形 / 写状态失败，只记 debug 日志；
页面显示「上次检查失败 + 时间」，不弹错、不影响任何功能、不重试到拖住前台。

**施工落点**：S14（与 §4.23 关于页 / 彩蛋同批）；helper 可提前进 §5.2 填缝车道。
新增文案一律走 `t()`（§4.17）。

- 代码放 `src/aris/infra/update.py`（与 `paths` / `branding` 同层的基础设施，**不进总线**：
  WebUI 路由、`serve` 启动各直接 import 它，和读 `paths` 一样）；**不新增服务名**。
- 它只经 `core.call("http.request")` 出网，因此 `infra` 在运行期依赖 `core` 的常驻服务面——
  这是 `infra` 第一次反向调用 `core`，允许（`core` 不是业务模块），但不要在 `infra` 里 import
  `core` 的其它东西，保持「infra 只管本机事实与路径」的边界。

---

### §4.23 关于页与彩蛋

**关于页**（WebUI / GUI 共用同一套前端；**布局等开发者出图**）：

- 中间是项目图标；下面一排联系方式（B 站、X、GitHub 等），链接收在常量 / 资源表里，**不硬编码进业务逻辑**；
- 图标下方一行**版本信息**（当前版本 + 检查状态，点一下即手动检查）+「不再提示此版本」+ 发布页外链，
  机制见 §4.25；
- 最后一个是**白色图标**：深色模式下也保持白色（不用 `currentColor`，用固定白 + 深色描边保证可见），
  点击触发彩蛋；图标本身不发散注意，靠颜色差被发现。

**彩蛋 = 纯外链**（2026-11-04 定，2026-11-20 复核）：

- 点击白色图标 → **新标签页**打开一个普通超链接（`target="_blank" rel="noopener noreferrer"`），
  播放器、封面、版权信息都由目标站点负责。
- **不打包、不内嵌、不直链音频文件、不提供下载 / 镜像**；包内不得出现任何相关音频文件
  （含衍生、重录、合成器复刻）。**「用户自备音频放 `<data>/easteregg/`」也不做**——它会把播放器与
  格式探测的复杂度拉回我们这边，收益远小于成本。
- 理由：词曲 / 录音的到期时间在中国与美国不同（词曲美国约 2039、pre-1972 录音约 2067），
  GitHub 全球分发要按美国法看；且 AGPL 覆盖不到第三方权利资产，发行包会出现「整体权利不清晰」。
  平台内容政策与跨境分发风险也不由我们承担。以上不是法律意见。

**彩蛋表**（2026-11-20 定）：

- 位置 `src/aris/webui/eastereggs.toml`，**随包只读**；不播种到 `<data>/config/`、不进设置页。
  `pyproject.toml` 的 `[tool.setuptools.package-data]` 要含 `"webui/*.toml"`。
- 结构：`[meta]` 总开关 + `[default]` 兜底 + `[[entries]]` 日期条目。示例：

  ```toml
  [meta]
  enabled = true

  [default]
  title = "东方红一号"
  url = "https://example.com/"
  description = "1970 年从太空播出的电子音"

  [[entries]]
  date = "04-24"          # MM-DD 每年重复；YYYY-MM-DD 只生效一次
  title = "东方红一号"
  url = "https://example.com/"
  description = "……"
  enabled = true
  # title_en / description_en 可选，英文界面缺省回落中文
  ```

- 字段：`date`（`MM-DD` 或 `YYYY-MM-DD`）、`title`、`url` 必填；`description` 只作悬停提示；
  `enabled` 默认 `true`。为英文留口：可选 `title_en` / `description_en`，缺省回落中文。
- 选择顺序：`YYYY-MM-DD` 精确匹配 → `MM-DD` 年度匹配（按文件顺序取第一条 enabled）→ `[default]`；
  同一天多条也按文件顺序取第一条启用的。全部不可用或 `meta.enabled = false` 时**不渲染白色图标**。
- 特殊日期可增删（如 ENIAC 建成、卡西尼号发射），全部写在表里，**不写死在代码分支**。
- 失败静默：解析失败、日期非法、URL 非法 → 跳过该条并记 debug，不影响其他条目与正常功能。
- 验收：单测覆盖精确优先、年度匹配、闰年 `02-29`、禁用条目、缺失回落；日期选择接受可注入的
  `today`，测试可回溯 / 冻结系统时间；文件本身做 schema 校验。

---

### §4.18 发布线与公开

- 发版流程见 AGENTS §8 / `docs/dev-flow.md`：`release/vX.Y.Z → main` 单 PR，合并后 tag，再 PR `main → develop`
  回合并；alpha 只在 develop。
- CHANGELOG 规则：根 `CHANGELOG.md` 只留 `[Unreleased]` + 最新版本，旧版本归档 `changelogs/`。
- CI/CD：tag 触发构建与发布；**文档站随发版构建 → v1.1**。
- 渠道发布（2026-11-01 定）：

| 渠道 | tag | GitHub Release | 方式 | 产物 |
|---|---|---|---|---|
| alpha | `alpha-vX.Y.Z`（develop） | pre-release | 自动发布，notes 取 `[Unreleased]` 快照 | 无（源码） |
| beta | `beta-vX.Y.Z`（main） | pre-release | 自动发布 | 有 |
| 正式 | `vX.Y.Z`（main） | draft → 人工发布 | 人工核对 notes + 产物后发布 | 有 |

GitHub 的 `latest` 自动指向最新非 pre-release；alpha / beta 不会抢 latest。
- **宣传与公开节奏（2026-11-03 定）**：**正式版发布时一次性公开**（公告 + 视频），alpha / beta 阶段
  不对外宣传；**宣传视频由开发者本人制作**，不外包、不找素材拼贴。**域名与文档站 → v1.1**。
- 彩蛋见 §4.23。
- 组织与对外名已定为 `aris-project-ai` / `Aris Lyra`（仓库 `Aris-Lyra`），URL 与元数据已同步。
- **许可合规（2026-11-01 定）**：本项目设计**大量借鉴 AstrBot（AGPL-3.0）**，PDF 用 **PyMuPDF（AGPL）**，
  因此采用 AGPL-3.0-or-later 是合规选择；`NOTICE` 除第三方依赖外，增加「设计来源与参考项目」一节；
  WebUI 关于页放源码链接与参考项目清单（§13 网络交互要求）。

---

## 3. 待收口项

- **HTTP 请求日志的采样 / 展示细化**：当前只保留 4xx / 5xx 在控制台（2xx / 3xx 降 DEBUG）；更细的日志控制留到本批或 S13 收口。

- **模型提示词英文版（顺 i18n）**：中文提示词常量的英文版本随 i18n 一起评估，见 `todolist.md` #60。
- **取消多配置档（配置项切换）**：砍掉多档机制，配置收回单套 config/*.toml。理由与迁移口径见 todolist.md #59；开工前与开发者确认存量配置处理方式后再动手。
