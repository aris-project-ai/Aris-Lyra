# 待办事项

> 下方条目排名不分先后；「开工前最高优先级」单列，两项完成并拍板前不进入 v1 施工。**重大功能开工前必须停下来告诉开发者，不是每个小改动都问**：`WebUI`、`memory`、`S1-S14`、`Sx`、`WebChat`、`S2/S8/S11`、`S10`、`decision`、`S5 inference`、`S9`、`S13`、`S14` 等先读契约 + 说清计划 + 等确认；文档整顿不是功能实现；trivial/no-increment/小修/测试不重复打断。

## 开工前最高优先级（2026-11-20 定）

- [x] **开工前 1：重评 v1 施工顺序**——**现有 S1–S14 单向门优先顺序合理，不改**（主要目标防返工；其他优先级较低；`docs/process/v1.0.0-plan.md` §5 + §5.2.1 + §5.3 + `Sx` 出口已对）；
  **不新增批次、不另开第二遍**；**每批出口见 `docs/process/v1.0.0-plan.md` §5.1 + 对应 `Sx`**；**填缝 `§5.2`**；**`§5.3` 顺序禁令**；
  **必做**=Sx 出口 + `check.sh` + `serve` 实跑 + `MEMORY`/`docs` 同步 + `CLI≥前端`；**可砍**=仅填缝可插空 + v1.x，**v1.0 必做不砍**；
  **开工前 spike**=只 `S5 local decision 绑定` + `S10 local/memory binding`（其余不加 spike）；
  **结果不改 §5 顺序，无需重写 `v1.0.0-plan.md` §5**。
- [x] **开工前 2：文档当前切面化**——全仓现行文档只保留当前有效结论（现在是什么、决定了什么、还没定什么），删除被覆盖的旧结论、重复叙事与过期版本 / 日期 / 批次口径；历史过程进 `docs/archive/`，不留在现行文档。范围含 `AGENTS.md`、`docs/forAiDoc/`、`docs/process/`、`PROGRESS.md`、`todolist.md` 与人类文档；`README.md` / `Aris-Lyra.md` 改前单独确认；**`MEMORY.md` 当次已授权可改、功能不变（授权仅限这次切面化，平时改前仍需开发者批准）**；`docs/archive/`、`changelogs/` 与 `CHANGELOG.md` 历史段不动。验收：同一事实只剩一处、无互相矛盾的版本 / 批次 / 状态、链接与命令可用、每份文档头部状态与代码入口准确。**开发者口头解释的原因/取舍也必须当场写进对应文档，不只留在对话；`S14` `CONTRIBUTING/SECURITY` `S14` 原因、`SERVE` `S14`、menu、no-increment、`MEMORY allowed`、`API-CALL`、`S13 Python`、`raw` 等不能只解释不落地；再次出现同样歧义视为文档整顿未完成。**

- [ ] Bug fix
- [ ] WebUI重整，分为Dashboard与WebChat
- [x] WebUI 侧栏菜单清单（采用建议；不过度设计；代码先做外壳与分组容器）：
  `Dashboard | Chat`；Dashboard：**总览 `/` / 记忆 `/memory` / 历史 `/history` / 知识库 `/knowledge` / 连接 `/providers` / 模型管理 `/models`**；
  **工具**：`工具 `/tools` / 技能 `/skills` / MCP `/mcp` / 任务 `/autorun`**；**日志**：`日志 `/logs` / 审计 `/audit`（默认 hidden，`webui.show_audit=true` 才显示）**；
  **设置 `/settings` / 关于 `/about`**；Chat 侧栏换角色列表（No sessions）；`hidden`/`advanced`/`experimental` 实验室；`memory` 与 `history` 分开；`provider` 与 `models` 分开。
- [ ] WebUI 关于页（功能与彩蛋表已定，见 `docs/process/v1.0.0-plan.md` §4.23；布局等开发者画图）
- [ ] 重做横幅图片（开发者本人制作，`assets/banner.png` 与 `src/aris/webui/static/banner.png` 同步替换）：当前图上仍是 `Aris Project`，需改为 `Aris Lyra`
- [x] 宣布项目公开
- [x] 类型化总线迁移（MMCB；S10.5：服务契约化、事件、全仓 mypy、MCP 并入 behavior、`inference.chat` 补全；施工见 `docs/process/v1/S10.5-mmcb.md`）
  - **后续可选收窄**：宽类型 `JsonObject` 载荷按消费方需要补 TypedDict / dataclass；将来做热重载时需处理 `reset_runtime()` 后实例服务重绑。
- [x] 微信 ClawBot 消息平台（`weixin_clawbot`；个人微信单聊、本人扫码绑定、核心文本链路；后续能力见 `docs/forAiDoc/WEIXIN-CLAWBOT.md` §6）
- [x] **重资源三档启动策略**（S10.6；施工见 `docs/process/v1/S10.6-startup-modes.md`）：`always` / `on_demand` / `lazy`，**默认 `on_demand`**；作用对象 = 便携 PG + 本地模型运行时 + 记忆；模块级布尔开关仍表示「启用与否」。**按需判据**：启用且有实际消费者（如启用记忆且有角色绑定记忆库）；知识库作为**条件消费者**（有文档才需要 PG / embedding），不单独纳管；**WebUI 不算 PG 消费者**（离了 PG 可降级运行）。`lazy` = 首次真正调用时才拉起（需单飞锁与阻塞处理）。
- [x] 系统 PostgreSQL 优先与 WebUI 便携安装按钮（S11.1；口径见 `docs/process/v1/S11-decision-autorun-knowledge.md` §3）：系统要求不满足或无系统 PG 时给可操作提示与按钮，不自动下载、不删 `pgdata`；连接外部已运行的 PG 服务降为实验性
- [ ] 对于发行版进行软件包打包（v1：进源只走 AUR 的 `aris-lyra`，deb 与 Gentoo ebuild 只挂 Release / 本地 overlay；打包版启动为 `arisl serve`，`arisl` 仅用于打包版）
- [ ] Live2D 支持（v1 不做，v1.x）
- [x] 记忆系统和角色系统
- [x] 迁移config至data
- [x] 全新的备份系统
- [x] WebUI设置界面（单套列表 + section 分组 + 搜索；不拆简单 / 高级两套视图，2026-11-03 定）
- [p] 项目标准化（CI 已随 v0.4.5 落地；文档重整余下部分在 v1.x）
- [ ] 许可证合规（NOTICE + 第三方许可清单、发行物附 COPYING、WebUI 关于页源码链接）
- [ ] 文档重整（含两类当前缺失的文档：面向插件的**行为文档**、面向贡献者的**核心开发文档**——如何开发新模块 / 如何在现有模块上扩展。内容不止这些，具体范围到时再定；**动笔前先调研优秀文档架构**（如 Diátaxis、Write the Docs、成熟项目的 `docs/` 组织）并给出建议，再决定怎么写。v1 不做，随文档重构一起）
- [x] git中取消跟踪docs/archive
- [x] 全面取消多配置地点，配置完全归于<data>/config/*.toml（.env也迁移）
- [x] 密码和 api key 加密（已定不做：0600 权限 + 只存 key 名 + 展示脱敏）
- [ ] v1.0.0后续版本如果有破坏性更新，需支持老版本向新版本迁移（用户同意后）
- [x] memory-lite和sqlite
- [x] 给予用户更多可设置项（2026-11-11 定方向：直接给扁平配置键，不做预设 / 档位；人格与表达归角色提示词 `prompt.md`；2026-11-22 收口：三个域逐项定完，见下面三条）
- [x] 用户可设置项·记忆（2026-11-22 定）：配额 / 阈值 / 晋升窗口 / 人物卡上限 / 注入条数等改为 `memory.toml` 扁平键，
  **设置页默认隐藏**，由记忆 tab 的「高级记忆参数」统一放出（打开弹风险提示，原「高级检索参数」并入）；
  消失阈值 / 关键阈值 / 半衰期预设 / 单条字数继续留常量。清单见 `v1.0.0-plan.md` §4.7。
- [x] 用户可设置项·平台行为（2026-11-22 定）：@ / 引用给 `platforms.toml` 的 `allow_mention` / `allow_quote`
  （默认 `true` = 模型标签自主，`false` = 一律不带；**不做强制档**——一轮对应一批入站消息，没有唯一发送者）；
  合并窗口 / 累积上限 / 队列 / 时间间隔已是键；回复前缀与分段归 `prompt.md` 与本地规则，不给键。
  **待定**：分段规则的（最小长度 / 最大长度 / 间隔）是否也给键——v1 倾向留常量，实测后再提。
- [x] 用户可设置项·模型与成本（2026-11-22 定）：输出预算 `chat.toml` 的 `max_tokens`（空 = 提供方默认）
  v1 只做全局，逐模型覆盖归模型元信息、留 v1.x；上下文长度来自模型元信息不给键；
  fallback 链在 `providers.toml`；会话复用间隔 `chat.toml` 的 `session_idle_hours`（默认 24、上限 120）。
- [ ] 插件系统（参考Astrbot,由于我们使用cmcb但别人不一定，而且不一定所有人都愿意用cmcb,因此需要提供兼容层）→ **v1.1**（v1.0 不做，草案在 `docs/process/v1.1-plugin-system.md`）
- [x] autorun自动任务（S11.2 后端 / CLI，`alpha-v0.8.2`；任务页留 S12）
- [x] 批间打断（S11.2.5，`alpha-v0.8.2.1`）：输出中被新封批打断当前轮（请求级取消 + 同轮重新决策；有 content/reasoning 输出才打断、每轮上限 3、不写 partial；工具段不打断；decision_batch 聊天判「说」才打断）；S12 QueueDock「强制打断 + 立刻接新消息」共用同一原语；施工见 `docs/process/v1/S11.2.5-chat-interrupt.md`
- [ ] autorun 的 basic 任务（不依赖 LLM / decision 的注册 handler）：**留待以后商讨**；v1 不加的原因是固定文案直发平台或只写审计不符合「赛博生命」定位（不经过角色判断与人格），Maibot 的桌宠提醒属于外部客户端形态；v1 autorun 只有 agent 任务，到期经决策门或进会话队列由主 LLM 判断
- [x] 消息平台连接（v1 做 Matrix；OneBot 暂不做）
- [ ] 多模态、全模态模型支持（v1.x 的「多模态全双工」见本文件第 30 条）
- [ ] 本地模型支持与本地模型页（v1.0 做 chat + embedding + decision；决策模型托管但暂不推荐模型，本地双工延后 v1.x；施工见 `docs/process/v1/S5-local-inference.md`，契约见 `docs/process/v1.0.0-plan.md` §4.29；**界面由开发者设计**）
  - **本地模型页（S8，不在 S5）**：S5 只交数据接口 `inference.page.overview`（已完成），
    **页面由开发者设计**（`docs/process/assets/local-models-2026-11-18.png` +
    `tmp/webui-reference/local-models.html` 草图）。S8「设置页完整」时按图落地，含：
    - 主页面：标题 + 刷新 / 新建，卡片网格（名称 / 类型徽章 / 当前文件与后端 / 状态行 / 两个圆形按钮）；
    - 卡片外三样：运行时折叠一行、下载进度条与队列入口、硬件一行（可点开明细）；
    - 管理弹窗：来源三选一（推荐 / 网络下载 / 文件导入）、类型、量化版本列表、运行参数、
      加载方式、高级选项（折叠 + 风险确认）、限制说明、动作按钮；
    - 必须覆盖 9 种状态：首次四空、加载中、下载中、校验中、显存不足、运行时损坏、下载失败、离线、无 GPU。
    - **自定义模型界面**：网络下载 / 本地文件导入两条路径都要有，字段对齐
      `aris inference models add` 的 CLI 参数（kind / dimension / pooling / 前缀 / max_length）。
- [ ] embedding 推荐默认切换为 `granite-embedding-97m-multilingual-r2`（384 维；Bekko a25m 不再推荐；311M@384 质量档；**旧库直接删除、不做迁移**——目前只有测试数据；需实测 CPU 延迟 / ONNX vs OpenVINO / 重索引；契约见 §4.6 / §4.29）
- [ ] 双工协议适配层（**v1.x**；v1.0 不做全双工，只保留 `full_duplex` 能力名 + `FullDuplexAdapter` 接口文档，`openai_live` 加载器拒绝；v1.x 只做 **`openai_live`** 协议族 / GPT-Live，模型由用户维护、代码不硬编码版本，mock / 契约测试；OpenAI Realtime / 本地 vLLM-Omni / Gemini Live 留更后；契约见 `docs/process/v1.0.0-plan.md` §4.28）
- [x] 决策模型支持（S11.2 门控与攒批已发 `alpha-v0.8.2`；自主回复 / 自主操作门控；远端 + **Aris 托管本地决策模型**，标准 `/v1/systemone`；不做主模型兜底，密集消息攒批；**暂不推荐具体模型（未实测）**；契约见 `docs/process/v1.0.0-plan.md` §4.12，本地落点见 `docs/process/v1/S5-local-inference.md` T10）
- [ ] v1.x：借鉴 SurfCore（Mieksido/surfcore，v1.0 之后到 v2 之前，不进 v1.0 核心决策）
- [ ] v1.x：主管理员账户（人格化管理员提示注入）——**落地时补平台 `/#model` 的管理员权限门**（T10.5 先不设权限门；见 S7 §手动切换）
- [ ] v1.x 评估：生活化主动联系（状态/日程/关系 → 行为候选；v1.0 的主动联系只走 autorun + 决策模型）
- [ ] v1.x：群聊全量历史持久化 + 工具查询
- [ ] v1.x 参考：重看「我会永远陪着你」插件（v7.1.3，已 clone 到 `tmp/plugin-private-companion`）——上轮只取了 6 条，记忆侧不采纳；消息投递 / autorun / 提醒还没细看
- [x] 回复拆多条（模型分段）——提前进 v1.0（2026-12-03 定：平台回复走 send_message 工具，多次调用即分段，见 v1.0.0-plan §4.4）
- [ ] v1.x 候选：情绪/状态记忆
- [ ] v1.x：决策上下文超长截断策略（decision_batch 环形缓冲 / autorun 决策 state 中单条消息过长时的截断或省略规则；防 context rot 与极端长消息撑爆决策输入；与 `persona_max_chars` 等预算键配套设计）
- [ ] v1.x：插件 LLM/结果钩子扩到 AstrBot 全量（on_waiting、工具前后、agent 开始/结束、消息发送后等）
- [ ] v1.x：知识库 rerank（成本敏感，v1 只留接口默认关）
- [ ] v1.x：通知开关与通知功能完善（notify 推送现随 LLM 连接异常等事件触发且无总开关；细化事件类型与配置——2026-12-04 开发者提出）
- [ ] v1.x：角色级搜索记录查看（按角色分区查看历史搜索记录；2026-12-29 开发者提出）
- [ ] v1.1：文档站（VitePress）+ 域名（v1.0 不做，§4.16）
- [ ] v1.1：aarch64 / 交叉编译、deb / AppImage / Windows 打包
- [p] 制作图标与更改项目定义
- [x] 开发流程文档（从创建分支到更新版本）
- [ ] 制作宣传视频
- [ ] 统一连接路径&接入点
- [x] LLM连接与提供商完全重构
- [x] LLM fallback 重定（默认模型必配 → 出错发占位 → 同模型同提供方重试一次 → 全局一条链；不竞速、不粘滞，2026-11-08）
- [ ] 知识库分组
- [ ] 日志优化（可读性与检索）
- [ ] 加强路径守卫测试（只白名单 `paths.py`；覆盖 f-string / 字符串拼接；扫描 templates 与脚本）
- [ ] 知识库二期（S11.3，含前置结构批 `core/connection` 伞形；后端 / CLI，S12 页面；外联 embedding 三适配器，连接 providers.toml + 顶层 `embedding_model`；施工见 `docs/process/v1/S11.3-knowledge-v2.md`）
- [ ] 知识库-lite（不依赖 embedding 的纯关键词版；方案未定，v1 不做）
- [ ] 从zip导入skills
- [x] 切换项目许可证为AGPL
- [x] 增加只在develop发布的alpha-渠道
- [ ] 彩蛋（外链表形态已定，见 `docs/process/v1.0.0-plan.md` §4.23；S12）
- [x] 模块开关&工具开关（模块开关随 v0.4.4 落地；工具开关 S1 T3，`tools.toml` 的 `[disabled].tools`）
- [x] 取消models.dev获取元信息，直接从提供商获取（S7：`aris llm fetch` 只问提供商，`models.dev` 依赖已删）
- [x] 将项目对外名定为 Aris Lyra（与 Project AIRI 作出区别），并将项目移入 Github 组织
- [x] 定v1大版本开发代号为"跨越"("Cross")


---

## 备注（2026-10-28 定）

> 上方条目保持原样，这里只记阶段划分与已定决策。

### 两阶段
- **阶段一 beta-v0.4.3 → 正式 v0.4.4（地基版）**：路径与配置收口、CLI 事实入口、模块开关、退休机制退役、工程小件。不承诺旧数据 / 旧配置兼容。
- **阶段二 alpha-v0.4.6 → 正式 v1.0.0**：项目标准化、备份系统、WebUI 重整与设置页、统一连接路径、LLM 提供商重构、memory / 角色、打包与分发、公开。

> 阶段一（v0.4.4）已完成；阶段二进行中，施工入口见 `docs/process/v1.0.0-plan.md` 与 `docs/process/v1/`。

### v0.4.4 范围（W1–W6）
1. **W1 统一数据目录**：新增 `paths.py`；解析顺序 `ARIS_DATA_DIR` > 开发树 `./data` > 安装 `~/.aris-lyra`（见下文「安装态数据目录」）；清除硬编码；加守卫测试；`aris info` 打印解析结果。
2. **W2 配置收口**：`<data>/config/` 为运行时权威，模板随包（`src/aris/seed/config/`）首次幂等播种；**`.env` 不搬家，改为 TOML 并入 `<data>/config/`**（不再保留 `.env`；拆 `settings.toml` + `secrets.toml`，后者 0600；加载器改为「先读 TOML，再把 key 字段 setdefault 进 `os.environ`」以保住 provider 的 `api_key_env` 链路）；删除 `.env.example`，变量清单由 `aris config env` 只读展示；**不做自动迁移**（v1.0 前不承诺兼容）；同批改 `README.md` 快速开始——去掉 `cp`，目标形态是 `uv sync && uv run aris serve` 一条命令。
3. **W3 CLI 事实入口**：`aris info` / `aris config path|list|show|validate`（只读，不写配置）/ `aris modules list|status|enable|disable`；模块开关 7 个（store / knowledge / mcp / behavior / webui / character / voice），`modules.toml` 统一，`knowledge.toml.enabled` 并入；关闭时日志报错、不退出程序。
4. **W4 架构原则落地**：`serve` 只做组装与启动，**任何模块不得 import serve**；`get_runtime` 等运行时对象移到 `behavior/runtime.py`；加守卫测试。
5. **W5 LLM 退休机制退役**：`fetch` 只把同步后消失的模型写入 `<data>/state/llm-list-missing.json`，`aris llm missing list` 与 WebUI 只读查看。
6. **W6 工程小件**：AGPL-3.0-or-later、alpha 渠道（占号）、`git rm -r --cached docs/archive`、`docs/dev-flow.md`（人类文档）、`CLAUDE.md -> AGENTS.md` 软链。

### 已消歧
- 模块开关按模块粒度；工具开关 v1.0 再做（`ToolSpec.enabled` / `owner` 地基已存在）。
- 用户主动关闭的模块被依赖时：**记 error 日志、跳过依赖方，不退出程序**；`required` 只保留 `store.db`。
- CLI 不负责配置写入（查看 / 校验即可，编辑交给编辑器）。
- alpha tag 形如 `alpha-vX.Y.Z`，只在 develop，**占用数字线**。
- 旧配置 / 旧 `.env` 的迁移与兼容性：v1.0+ 再做。
- `.env` 的去向是**转成 TOML 并入 `<data>/config/`**，不是原样搬进 `<data>/`；拆分方案已定：`settings.toml`（启动参数）+ `secrets.toml`（密钥，0600）。
- 图标、CI、项目标准化、彩蛋、备份、公开：v1.0 或之后。

### 仓库形态（2026-10-29 定）
- **单仓多构建单元**：`src/aris/` 后端；`webui/` 前端工具链（UnoCSS + Alpine.js，产物入库）；`docs/` 文档站（VitePress，独立 lock）；`packaging/` 发行配方。文档站不拆仓库；桌面 GUI 不在本仓（独立项目 / 外部客户端）。
- **构建隔离**：普通 `uv sync` 不装 Node、不构建前端；WebUI 产物已随仓库提交（`scripts/build-web.sh` 可重建）。
- **发行包**：包名 `aris-lyra`，单命令 `arisl`（启动器）；
  `arisl` 入口显式注入 `ARIS_DATA_DIR`。同仓、同 CI、共用 `__version__`。
  安装布局与首启流程见 `v1.0.0-plan.md` §4.15 与 `docs/process/v1/S13-packaging.md`。
- **何时升级 workspace**：后端确需拆 `core` / `store` 等多包时，改用 uv workspace / pnpm workspace，仍是单仓，不拆多仓。
- **仓库体积**：大资产（图标源文件、宣传视频、截图）走 release 附件，不进 git；`docs/archive` 按计划取消跟踪。

### 安装态数据目录（2026-11-06 定）
- **包安装**用 `~/.aris-lyra`；**源码树**用项目根下的 `<data>/`。
- 解析顺序 `ARIS_DATA_DIR` > 开发树 `./data` > `~/.aris-lyra`；不做 XDG、不上 Flatpak
  （参考：AstrBot 桌面包用 `~/.astrbot`）。
- **本项目不上 Flatpak**（开发者 2026-10-30 明确），所以 XDG 的沙箱优势不成立，主要看备份与习惯。
- 决定后只需改 `paths.py` 一处 + `tests/test_paths.py` + 施工文档。

### v0.4.4 施工进度（已发布）
- W1–W6 已完成，`v0.4.4` 于 2026-10-30 发布（施工文档已归档）。
- 技术债（建议项，本阶段未做）：`cli.py` 拆包；模块开关测试的总线快照隔离（3.5）。

## v0.4.5 标准化（v1.0 开发正式启动前必须完成）

> 目标：让项目看起来与维护方式符合「标准开源项目」。CI/CD 与 i18n 不在本阶段（v1 期间做）。

### A. 提交记录（head / body / footer）
- [x] 规则写清：AGENTS.md §8、docs/dev-flow.md §4（footer：Refs / Closes / BREAKING CHANGE / Co-authored-by）
- [x] commit-msg hook 增加 footer token 白名单校验（仅在有 footer 时校验，避免误伤）
- [x] 新提交按规则带 footer（有可关联 issue/PR 时；没有可关联内容不硬凑）

### B. 文档
- [x] changelogs（README + 0.4.4 + unreleased）
- [ ] CONTRIBUTING.md / SECURITY.md **保留 0 字节占位**，S14 按「面向人类、不引用 AI 文档」重写正文（见 #51）
- [ ] 用户文档体系：docs/zh（与 docs/en）→ **v1.1 随文档站一起做**
- [x] README 升级：简介、快速开始、许可证与徽章（v0.4.5）；截图与文档索引 → v1.1
- [x] forAiDoc 清理：skills-backup、discuss-2026-09-28.md、Project-Aris.drawy、PLUGIN、DOCS-SITE、
      SECURITY-AND-REFACTOR-PLAN、referenceDocumentation、v0.4.4 施工文档 → `docs/archive/`（本机保留、不再跟踪）
- [x] 0.4.5.1：归档 `V1.0-PLAN.md`，同步 AGENTS §10 / §12；`WEB-SEARCH` / `EMBEDDING` /
      `TUI-问题修复` 的重写 / 归档要求写进 `docs/process/v1.0.0-plan.md` §10.1

### C. 项目结构
- [x] datadir.py 并入 paths.py（数据目录只有一处来源）
- [x] 顶层基础设施收进 `src/aris/infra/`：paths / settings（原 config）/ toml（原 cfgtoml）/ modules / logging / branding
- [ ] tests/ 按模块分组或加 README；测试支持代码收口到 tests/support → **S14 前**（见 #17）
- [x] docs/ 目录边界：`forAiDoc`（AI 契约）/ `process`（阶段过程）/ `archive`（本机存档，不随仓库）；
      用户/开发文档语言结构随 v1 文档站一起规范（docs/zh、docs/en）
- [x] oldWish 迁出主仓库：独立仓库在 `tmp/oldWish`（带历史），主仓库与 fork 已删除该分支

### D. CI/CD（v1 期间）
- [x] CI：PR 与 develop / main 推送跑 ruff / mypy / pytest；发版 PR 加真库 + embedding；alpha tag 跑 smoke（v0.4.5）
- [x] 0.4.5.1：修 `check` 的 PG 探针假失败；`integration` 用 `ARIS_PG_SOURCE=project` 强制便携 PG
- [ ] 打包（后端 + WebUI）后加构建 / release 产物步骤
- [ ] CD：tag 触发构建与发布（等发行包形态稳定）

### E. i18n（v1 期间）
- [x] 用户可见文案集中到常量 / 资源（先做后端，不引框架）—— S1 T2：`t()` + `src/aris/locales/`
- [ ] 至少支持中 / 英；后续再评估其它语言 → **S14（i18n 收口，CLI 中英走查）**

### v0.4.5 施工进度（已发布）

- 2026-11-01 发布 `v0.4.5`（tag `v0.4.5`）：W1 变更记录、W2 CI 分档、W3 发版脚本、W4 文档与合规。
- 发版时 `main` 上还没有 workflow，首次 release PR 走了 bypass 合并（bootstrap）；此后按正常 auto-merge。
- 遗留：`check` 的 PG 探针假失败、`integration` 选中系统 PG 缺 pgvector——均在 0.4.5.1 修复。
- 本版不做：`session_cooldown_days`（代码里尚无消费方，留到 v1 会话落地）、GitHub Release、打包、文档站、i18n。

### v0.4.5.1 收尾（2026-11-03）

- [x] 修 `check`：`test_probe_runnable_real_binary` 的跳过条件移到用例内（模块级 `skipif` 早于 fixture）
- [x] 修 `integration`：新增 `ARIS_PG_SOURCE=auto|project|system`，CI 设 `project` 强制走 `<data>/pg`
- [x] `docs/dev-flow.md`：修正 fork PR workflow bootstrap 的错误陈述；`gh` 命令改为网页优先
- [x] `PROGRESS.md`：刷新到 0.4.5 / 0.4.5.1
- [x] `todolist.md`：结算 v0.4.5（文档体系与 i18n 移交 v1.x）
- [x] `V1.0-PLAN.md` 归档，AGENTS §10 / §12 同步
- [x] 发版：`bash scripts/release.sh 0.4.5.1` → 归档 `[0.4.5]`、封 `[0.4.5.1]` → PR → tag（tag `v0.4.5.1` 已打）

- v1.0 决策收敛（2026-11-03）：记忆系统对外名 AMS（2026-11-16 由 APEMS 改名）、插件推迟 v1.1、决策模型去掉 `main_llm`、
  记忆晋升与共享额度等，详见 `docs/process/v1.0.0-plan.md`。

---

## 2026-11-08 新记待办与问题

> 开发者口述后记下，未排序、未定归属版本；待商议时再落成正式决策。

1. **[x] LLM 错误兜底文案的平台适配（2026-11-16 已定）**：改为**三态可配**——`off` 不开启 /
   `raw` 直接报错（服务端映射后的摘要，去掉敏感内容）/ `custom` 自定义（默认 `help`）；
   只管 **LLM 输出相关错误**，不是任意异常。现 `settings.llm_error_message`（Morin 那句）退役，
   想保留就填进自定义文本。契约见 `v1.0.0-plan.md` §4.27 ⑬，随 S9 平台接线落地。
2. **[x] 记忆原文存储（S10 已落地）**：**原文全量保留 + 向量化**，`raw` 检索走向量 + 关键词混合
   （禁止裸 LIKE）；契约以 `MEMORY.md` 为准。
   检索参数（RRF k / λ / MMR）做成配置项（`advanced`），设置页默认隐藏，随「高级记忆参数」开关放出。
3. **多角色同时运行**：**v1 做**。每个角色独立会话 + 串行队列，文本可同时处理；
   音频独立 TTS 队列 + 全局混音，**默认允许重叠、不 ducking**；角色间对话互相注入发言；
   每角色可绑自己的 LLM 提供商 / 模型。详见 `docs/process/v1.0.0-plan.md` §4.8。
   （会话 / 队列 / 记忆隔离已随 S10 落地；音频混音随 v1.x 语音批次）
5. **Live2D**：远景，已有条目（v1 不做，v1.x）。
6. **[x] core 模块大优化（S7 已落地）**：范围：LLM 引擎拆分、工具循环可控性（可中断 / 统一超时 /
   错误归一）、工具循环并行调用；fallback 最终口径另记（第 15 条）。见 `v1.0.0-plan.md` §3.9。
7. **[x] `cli.py` 拆分（2026-11-28 已定：独立顶层包 `aris/cli/`）**：**v1 做**，S1 后填缝（S7 填缝已落地）；**不放 `core/`、不做可开关 CMCB 模块**；
    结构 = `cli/__init__.py`（只导出 `main`）+ `__main__.py`（转发）+ `parser.py`（顶层 argparse，含 **`--version` / `--help`**）
    + `main.py`（只分发）+ `commands/*`（**一个命令域一个文件**，各自带 subparser 注册函数，`main.py` 只 import + 调用）；
    分组按 `cli.py` 现有 1302 行 57 `_cmd_*`：info(含 version/doctor/services) / config / modules / serve / db / store /
    llm / chat / knowledge / character / memory / platforms / tools / inference / autorun / search / logs / components / status；
    **`--version` 从 `src/aris/__init__.py.__version__` 取（唯一源，不抄第二处）**，**`--help` / `-h` 走 argparse 原生**；
    `aris = "aris.cli:main"` 不变；`arisl` 命名不动；**纯搬运不改行为单独提交**；
    验收 = `bash scripts/check.sh` + `aris --help` 不变 + `aris services list` 不变；
    **WEBUI「不拆CLI→共享底层」与 prep CLI 拆分消歧**（§全面消除歧义）。
8. **arisdk**：**v1.x**。思路参考 neuro-sdk：WebSocket + 类型化 action 协议（Context / Registered actions /
   Forced actions），让外部程序 / 游戏声明动作、Aris 返回动作名 + JSON。
9. **选择性回答 + 非逐条请求**：选择性回答已有设计（§4.4 门控档位
   `only_trigger` / `probability` / `decision_batch` / `always`）；「非逐条请求」**已定**：
   入站待处理缓冲按 `chat.toml` 的 `batch_window`（默认 1.5 s）/ `batch_max_messages`（默认 8 条）/
   `batch_max_tokens`（默认 4000）合批，`buffer_scope` 默认 `per_chat`、可切 `session`，
   不依赖决策模型开启。
10. **日常 ftf 对话**：**v1.x**。参考 AstrBot 插件或 AIRI 的做法；与语音链路耦合。
11. **游戏接入**：**v1.x 以后**。可参考 neuro-sdk 的类型化 action 协议。
12. **知识库（S11）**：按库配置 v1 **不做**，全局一套（`meta` 空着）；上传任务保持内存态，
    补 `content_hash` 全局去重（不同文件名同内容直接 skipped）。
13. **skills 导入（S11）**：同名拒绝、要更新先删；体积上限做成 `skills.toml [import]` 配置项
    （默认 10 MB / 500 条 / 2 MB，按解压后算）；导入 / 删除后标 `prompt_dirty`、下一轮重建
    system prompt；**不做**技能级开关。
14. **[x] 会话生命周期（S6 已落地）**：`/#new` = 上下文到阈值时的行为（事件总结 + compact 两次调用），
    不是清空；新增 `/#new-s` 强制开新会话。工具开关 / 技能变更 / 模型绑定统一标 `prompt_dirty`，
    下一轮重建 `history[0]`（一次性 cache miss）。
15. **[x] fallback 最终口径**：**已定（2026-11-08），S7 已落地**——默认模型必配；出错先发 `llm_error_message`
    占位 → 同模型同提供方重试一次 → 全局一条 `fallback_models` 链逐个尝试 → 全失败 / 无链就停在
    占位等下一次请求；不粘滞、不竞速、已输出内容后不切换。删除「同模型换提供方」与每模型自带链。
16. **mypy 范围**：v1 全仓 `src/aris`（S10.5 扩围，见 `docs/process/v1/S10.5-mmcb.md`）。
17. **tests 分组**：按模块分 `tests/<module>/`，`tests/support/` 留共享 mock，跨模块用例放
    `tests/integration/`；S14 前完成。
18. **GUI**：已移出本体（独立项目 / 外部客户端），不在本仓 v1 范围。
    托盘 / 通知 / 自动更新 / 全局快捷键 v1.x。
19. **`except Exception`**：继续用 ruff BLE001，降级日志固定带异常类型与上下文，不加自定义 lint。
20. **CONTRIBUTING / SECURITY**：`S14`，见 `todolist.md` `#51`；**时机 `S14`，正文程度 `S14` 再定；现在不知道怎么写，S14 根据 v1 实际开发 + 其他项目写；不阻塞 `S1`**。

## 2026-11-10 新记：笔记系统与人物卡

21. **[x] 删除测试 note skill（已删）**：`src/aris/behavior/skills/note/` 是早期测试直接进库的；
    仓库里已无该目录，`<data>/notes/` 不存在，无需清理。
22. **角色笔记系统（已定稿；2026-11-13 补时间戳）**：每角色（`cid`）一份，存 `<data>/characters/<cid>/notes.sqlite`
    （独立 SQLite，**不进记忆库**，切 full / lite / 换库都不丢，随角色目录备份与软删）；
    做成记忆系统里的**常驻工具**（不是 skill）：`memory_note_write` / `memory_note_read` /
    `memory_note_search` / `memory_note_delete`；一条笔记 = **一段纯文本，第一行即标题**（不单设标题字段）；
    检索用 `content LIKE`（**不用 FTS5 trigram**，也不做向量——500 条 / 2 MB 上全文索引无收益）；
    上限默认 **500 条 / 单条 4000 字**（进 `memory.toml [notes]`，可配，超限拒绝不截断）；
    v1 **不自动注入**，只由模型按需调用；WebUI + CLI 都提供管理入口。
    **时间字段（2026-11-13 定）**：加 `created_at` / `updated_at`（ISO8601 TEXT），供大会话视图按段归位；
    但**工具默认不返回时间**，模型明确要看时间时才给（WebUI / CLI 列表照常显示）。
23. **笔记重要度（v1.x 再议）**：是否给笔记加重要度排序 / 置顶 / 自动注入，先留待办，不进 v1。
24. **人物卡重要度与固定（已定稿）**：`memory_entities.importance`（0~100，**每张卡都有**，模型可标、
    用户可改）；初始分按来源：主人 80 / 有直接对话 50 / 只有事实 30；`importance_source` 只显示「谁设的」，
    **不做写入保护**。进上下文 = 当前发言人完整卡 + 固定卡 **≤3** + 重要度前 **3** 的精简卡，总卡数 ≤6，
    按 `entity_id` 去重、顺序稳定（保 KV cache）；**主人保底前 3**（选卡时先占一个名额，不把分数钉成 100）。
    前 15 名只打「重要角色」标签（**不改变列表排序**），另在提示里给名字索引，并在 `memory_find_person`
    时加权（**不改普通 `memory_search` 排序**）；抽取时能匹配前 15 别名的优先归并，减少裂卡。
25. **人物卡用户可改（已定稿）**：v1 明确「人物卡全部可编辑」——印象 / 重要度 / 固定位 / 槽位事实，
    用户 WebUI + CLI 都能改；模型可改印象与重要度。
26. **清理 SnowLuma 引用**：SnowLuma 已停，文档中相关描述（`v1.0.0-plan` §4.4 / §4.22）后续统一删；
    现在先别删，留待办。
27. **人物卡防污染（已定稿）**：不做 stub / active / archived 状态机；**卡是派生的**——纯提及只建身份
    （`memory_entities`），**有事实 或 有直接对话**才算有卡，由查询现算、不存字段。列表按重要度降序，
    低于阈值（默认 20，可配）折叠进「其他」组，可展开；这是视图，不是数据库状态。
28. **人物卡读写工具补齐**：新增 `memory_find_person(name, limit=5)`（补上「写完看不到、所以改不了」的闭环，
    返回 `entity_id` / 重要度 / 槽位 / 印象 / 最近互动，前 15 加权）与 `memory_update_fact(fact_id, ...)`
    （只改既有事实，新事实仍只由抽取产生；更正 = 新行 + 旧行标 `superseded`，返回新 `fact_id`；
    记 `updated_by`）。防编造：工具描述写「不确定就不要写」，注入人物块注明「过往记录，可能过时，
    以对方当前所说为准」。
29. **`assets/aris-icon.png` 是开发者设计的项目图标**（2000×2000，黑体 `ARIS` + 左红右米色竖分，上下大留白）。
    **2026-11-10 定**：它是 **wordmark / 封面型**，不是应用图标——16~48px 下四个字母糊成一团，
    方形应用图标与 favicon 需要另做紧凑标记（单字母 `A` / 红米分色方块，由开发者设计）。
    - 母版**暂时留在仓库根目录**，不改名、不挪位置；
    - **不做 README 头图**：头图要长方形、更简约，另做一张；
    - **favicon + WebUI 图标集**（`icon-{16..512}.png` / `favicon.ico`）随 S13
      品牌资源同批做；派生图平铺进 `src/aris/webui/static/`，避免改 `pyproject.toml` 的 package-data。
30. **[v1.x 音频] 双工会话（2026-11-16 范围变更；2026-11-26 移出 v1.0）**：**双工会话形态进 v1.x**——
    输出流式期间新输入可立即进模型并影响本轮输出；与半双工并存，**共享内核、只换调度层**。
    **音频接入同样 v1.x**（STT / TTS 选型与实时音频链路）；架构必须能容纳多模态 /
    纯音频双工模型（市面上多数双工模型是多模态甚至只有音频）。
    三条路线长期并存，不是替代：①独立 STT → LLM → TTS（半双工，纯文本模型的唯一路径）；
    ②**手动模拟全双工**（取消当前请求 + 带新输入重发）；③**原生全双工**（模型侧同时收发）。
    **已定（2026-11-18，2026-11-20 去模型硬编码，2026-11-26 改定移出 v1.0）**：v1.x 只接
    **`openai_live`** 协议族（GPT-Live，模型由用户维护）云端原生双工（client delegation，Aris 跑
    agent / 记忆 / 工具）；文本仍走半双工 chat；打断、播放确认与落库口径见
    `docs/process/v1.0.0-plan.md` §4.28；只做 mock / 契约测试，发布标「未真机验证」。
    **v1.0 只留 `full_duplex` 能力名与 `FullDuplexAdapter` 接口文档，不建适配器 / 配置 / 语音入口。**
31. **v1.x：修复阈值总结导致的对话不连贯**：上下文到阈值时 compact 把旧历史换成摘要，语感会断；
    v1.0 接受这个代价，v1.x 再找更好的方案（例如滚动摘要、分层摘要、只压工具输出等）。
32. **行为文档（v1.x，人类向）**：每个模块「做什么、暴露什么服务 / 事件、何时触发、有什么副作用」，
    与 AI 向的 `docs/forAiDoc/` 契约文档分开；写作规范参考阮一峰《中文技术文档写作规范》
    （短句、先结论、少用被动、术语一致）。现有相关内容只在 `docs/process/v1.1-plugin-system.md`
    的「文档分三层」里提过一句，属于插件场景。
33. **v1.x：维护调用失败的复杂回落**：v1.0 的两次调用都走正常 LLM 重试 / fallback，全失败就整轮失败
    （不 compact、不回复）；v1.x 再考虑「只 compact 不抽取」「标记待补、稍后从原文补抽」
    「摘要失败退回机械摘要 / 直接截断尾部」等更平滑的降级。
34. **特殊人物卡替代角色提示词（v1.x 实验性功能）**：给每个角色加一张**专用人物卡**，比普通人物卡更详细
    （性格 / 说话方式 / 喜好 / 经历 / 关系态度等字段化），并**开放部分字段允许角色自己改**，
    以此替代静态的 `prompt.md` 人设正文。为省成本：**不因改动重写 system prompt**（保 KV / prompt cache），
    改过的字段在上下文**末尾再注入一遍**（增量提示），让模型注意到变化。
    - **已定（2026-11-10）**：开启该功能后，这张卡的内容**直接取代 `prompt.md`**，不是叠加；
      关闭则回落到 `prompt.md`。v1 的「`prompt.md` 放完整人设正文」契约不变，只是 v1.x 多一条替代通路；
    - **待议**：允许改哪些字段、有没有改动上限 / 频率限制 / 回滚与版本历史（人设漂移是真实风险）；
    - **待议**：卡片存 PG 还是角色目录 **已定（2026-11-13）：存 PG**——「记住别人」本来就是记忆的一部分，
      人物卡就在 `memory_entities` / `memory_facts`（以 `docs/forAiDoc/MEMORY.md` 为准）；
      换机靠全量备份 `<data>/`（含 `pgdata/`），**不做「换库不丢」**；角色笔记仍另走
      `<data>/characters/<cid>/notes.sqlite`，两者不混。
    - **2026-11-13 复看（未定，v1.x 开工前先定形态）**：本条与现有记忆体系大面积重叠——喜好 / 关系态度
      已有 `memory_facts`、经历已有事件、自我印象已有 `impression`；再新造卡片会成为第三套人设真相。
      且「卡片整体取代 `prompt.md`」与「字段可自改」冲突：身份 / 边界会跟着变成可改的。
      开工前先回答「是否复用记忆 + 只开自我写入」，别直接照本条开工。

## 2026-11-13 新记：待商议

35. **[x] 大会话 & 历史界面（2026-11-13 已定）**：独立 `/history` 页，去掉侧栏后左 1/3 列表 + 右 2/3 详情，
    右上消息、右下事件与笔记（只有大会话视图有下半），手机端竖排；左栏顶部角色下拉 +「小会话 | 大会话」切换；
    keyset 分页（列表 30 / 消息 50 / DOM 300），只读；大会话按最大间隔 < 2h 递归切分、按需重算；
    assistant 行带 `tools` 标签，不做关键词检索，深链留 v1.x。契约见 `docs/process/v1.0.0-plan.md` §4.26。
36. **开发细节补全（进行中：全局总则已定 2026-11-13）**：开发时一定会遇到、但现在文档里没写的细节——
    重试边界、并发与串行队列、幂等与去重、状态持久化位置、失败降级、日志字段、迁移回滚、
    前端交互与空态 / 错误态等。逐模块过一遍，补进对应契约文档或施工文档，不留在口头。
    **第一批（全局七条）已定**：重试 / 超时 / 幂等 / 日志 / 状态文件 / CLI 退出码 / 迁移口径，
    见 `docs/process/v1.0.0-plan.md` §4.27 ①–⑦。**第二批已定（2026-11-13）**：前端三态、
    长任务沿用 `webui/tasks`、轮次落库失败语义、并发锁、SSE 断线，见 §4.27 ⑧–⑫。
    **剩下**：各模块特有细节（chat 队列背压、memory 维护并发、platform 重连、
    serve 部分启动、store 连接失效、knowledge 摄入中断等），逐模块过。
    **已定（2026-11-20）**：chat 队列背压（溢出预览参数可配、WebUI 队列坞、`aris status` 聚合状态）；
    memory 维护并发（**不加锁**：串行队列 + 幂等 + 节流 + 代际标记；memory convert 阻塞式用户命令；
    模型主动写事件 / 新增事实留 v1.x；后台化预留「快照锚点 + 失效即丢弃」）；
    platform 重连（错误三分类、退避曲线、`since` 续传、`event_id` 去重、出站队列、账号级隔离、
    六档状态 + 圆点文字、优雅停机；见 §4.4、SERVE.md §3/§5）。
    **已定（2026-11-22）**：serve 部分启动（`fatal` / `required` / `optional` 三档、`ok` / `degraded` /
    `failed` / `skipped` 四态、退出码 0/1/2/130、收尾顺序、`needs` 只排序、单实例内核文件锁
    （`<data>/state/instance.lock`，不依赖 PG）、WebUI 端口 fallback；见 `SERVE.md` §4/§5）；
    单会话下的会话状态机（每 `cid` 唯一 `active`、执行时绑定、`session_stale`、缺失自动重建）；
    命令走控制项；两周记改为**不建会话行 + 轮末同步**；
    报错文案 扩到「整轮无法完成」并加角色级 `error_text`；**写库同步、不做异步回执**。
    **已定（2026-11-22，存储 / 知识库）**：连接池 `pool_timeout=5` + 开 checkout `check`、
    失败统一 `StoreUnavailable`（不带 DSN）、`store.ready` 用 2 秒借连接探活；
    知识库摄入每文档一事务、embedding 移出事务、不建状态列 / 不续传、
    文档级错误继续 / 环境级中止、索引失败不连坐；Ctrl-C 统一退出 130。
    见 `v1.0.0-plan.md` §3.7 / §4.9 / §4.27⑥，`KNOWLEDGE-BASE.md` §5.5。
**全面消除歧义**（开工前文档重整之前）：把当前仍散落的「待议 / 待讨论 / 未定 / 细节待议 / 已定但措辞打架」
一次扫清；**显然不把待议项遗留到具体施工时**（除非明确要求 / 明确标注为 v1.x / Sx 落地时定）。
先列清单再改，不自行拍板。
37. **消除歧义 & 消除自相矛盾**：全仓文档交叉检查（AGENTS / `docs/forAiDoc/` / `docs/process/` /
    `PROGRESS.md` / `todolist.md`）：同一事实只留一处，过期结论删掉或改成指针；
    冲突按 AGENTS 的权威顺序裁决。**发现冲突先记录，不擅自删不认识的改动。**
38. **[x] LLM 连接架构重整商讨（2026-11-20 已定）**：provider / model / 统一连接页 / fallback 链 / 决策模型之间的关系已收口——
    provider = connection（单层）、`api_format` 在 provider 层、引用统一 `provider/model`、id 创建后不可改、
    fallback 只保留顶层一条链；契约见 `docs/process/v1.0.0-plan.md` §4.2 / §3.9，
    施工见 `docs/process/v1/S7-llm-connection.md`。
39. **[x] S7 LLM 连接重构（2026-12-05 完成）**：T1 schema（单层 provider / 七 api_format / 引用 / 旧键拒绝）、T2 engine（单链 fallback / 删竞速 / 占位 / 空输出重试）、T2.5 工具循环（ToolSpec+4 / ToolResult / 串行+并行实验性 / 写关卡 / eager 配置）、T2.6 思考链管道、T3 三协议适配器骨架、T4 管理与 CLI（list/check/test/fetch + §6 引用扫描 fail-closed + CLI 拆分为 aris/cli/ 包）、T5 决策适配器（systemone / openai_decisions / local 占位）、T6 统一连接页骨架（完整 CRUD 随 S9）、T7 契约测试。真机验收（Ollama LFM3 / MiniCPM5）：对话 / fallback / 工具调用 / 联网搜索全链路通过。余：WebUI 完整 CRUD 随 S9；ToolCallAssembler eager 随协议适配完整接线；mypy 保持全绿。
40. **[x] S8 设置页完整（2026-12-06 完成）**：设置页消费 config.items（分类/section/卡片/搜索/配置档切换/三可见性标记/实验室 tab/condition 显隐通用机制）；白名单保存（未登记键丢弃+审计）+ 元数据类型校验；圆圈保存钮（参考图形态）；重启编排 serve/restart.py（provide system.restart / execv 同 PID / 遮罩轮询 / 侧栏持久提醒）；单实例锁 infra/instance_lock.py（serve+reindex 共用，SIGKILL 释放，execv 延续——真机实证）。分层术语定案：serve=编排层、core=领域能力层（防 AstrBot 结构误读）。逐点验收对照 S8-settings.md；857+ passed / ruff+mypy 全绿。余：热生效留 <module>.reload 约定。
41. **[x] S9 消息平台 Matrix（2026-12-07 完成）**：platforms 模块（10 文件）+ Matrix 适配器（8 文件：auth/sync/send/media/naming/events/adapter/e2ee）+ manager（owner 线程/六档状态机/退避/出站队列/账号隔离）+ 别名簿白名单 + 入站准入口（门控档位/命令拦截）+ send_message 工具 + 去重表 platform_events + WebUI 消息平台页（弹窗增删改）+ 段头格式。**真机端到端全通**：connected → 工具发送 → 服务端确认 → 优雅停机。920+ passed。余：E2EE 加解密（v1.x）、媒体发送、群聊多角色（§4.22）、decision_batch（S11）。
42. **[x] 消息平台首个实现改为 Matrix**：v1 只做 Matrix，平台抽象层保留；**OneBot v1 不做**（NapCat 停更、
    SnowLuma 转私有，协议端生态不稳定），将来若做目标是 OneBot v11（v12 仍在开发）。
    已定：密码 + token 登录（不做 OAuth2 / refresh token）、密码与 token 都存 `secrets.toml`（token 失效自动重登、
    沿用 device_id）、device_id 由 homeserver 生成且不轮换、别名默认不拼完整 id（用户可手填短别名）、
    自动进房 / E2EE 默认关、离线回放 60 分钟 / 每房间 50 条、入站图片上限 20 MB（均可配）、
    适配器目录 `platforms/adapters/`。（S9 已完成，见 #41。）
43. **[x] 自动检测新版本（2026-11-13 已定，进 v1.0）**：只查 GitHub Releases 的 `latest`（即正式版，
    天然不含 beta / alpha）；提示 = 侧栏品牌区一行 + 关于页一行，**点版本号那一行就是手动检查**；
    CLI 不加入口（源码用户 `git pull`、包用户走包管理器）；`update.toml` 的 `mode = auto|manual|off`
    + `interval_hours`；失败静默、可按版本忽略。契约见 `docs/process/v1.0.0-plan.md` §4.25。
44. **[x] 笔记简化（2026-11-13 已定）**：砍三样——① **标题字段**：一条笔记 = 一段纯文本，**第一行即标题**，
    工具描述里写一句即可；② **FTS5 + trigram**：改 `content LIKE` 全表扫（2 MB 量级毫秒级），不建虚表与触发器；
    ③ 冗余 `cid` 列（库文件路径已编码）。保留：每角色独立 `notes.sqlite`、**4 个常驻工具**、
    上下限 **500 / 4000 字可配**、`created_at` / `updated_at`（工具默认不返回时间）。
    契约见 `docs/process/v1.0.0-plan.md` §4.7。

## 2026-11-13 新记：DeepSeek API 适配器（**全部留 v1.x**，2026-11-13 定）

> v1.0 只保持现有 DeepSeek chat 兼容接入，**Search 引擎、全家桶、平台 API 一律不动**。
> 下面三条是已按官方文档核实过的事实，留作 v1.x 开工依据，不要在 v1.0 期间开工。

45. **[v1.x] DeepSeek 联网搜索 API 适配器**：DeepSeek 有**独立的** Search / Fetch JSON API，可直接进搜索引擎池
    （`behavior/search/`，现有 Bing 直连 / Tavily / Exa）。**已按官方文档核实（2026-11-13）**：
    - 端点 `POST https://api.deepseek.com/v1/tools/search`（`query` 1~128 字、`count` 1~50 默认 10、
      `need_content` 默认 false、可选 `ori_question` / `localization`）；`POST /v1/tools/fetch`
      （`url` ≤ 8192，返回 `title` + Markdown 正文）。Bearer 鉴权，与 chat 共用同一 API Key。
    - 返回 `results[]`：`rerank_score`（0~3，≥ 1.5 为优质）/ `title` / `url` / `snippet` / `summary` /
      `content` / `site_name` / `site_icon` / `date` / `authority`（0~4，-1 未知）。
    - 计费**只算成功请求**（Search 结果非空、Fetch 拿到正文）：每千次 5 元；QPS 按账号算，
      Search 100 / Fetch 25，与用哪个 Key 无关。
    - **别和「联网工具」混**：`deepseek_web_search` / `deepseek_read_url` 是 chat 请求里的服务端工具，
      结果以内容块回传、要原样带回下一轮；引擎池接的是上面两个独立端点。独立 Search 暂不支持图片搜索。
    - 落地：新增一个引擎（Key 复用 `DEEPSEEK_API_KEY`），默认是否进池 / 优先级 / Fetch 是否兼作「读链接」
      随实现定；整页正文要截断，别把整页塞进上下文。
46. **[v1.x] DeepSeek 对话应用 API（官方「全家桶」）适配**：指官方「构建 Chatbot」那套能力
    （`/zh-cn/guides/build_a_chatbot`），**不是**把所有 REST 端点接一遍。清单（2026-11-13 核实）：
    联网搜索、深度思考搜索、文件输入（PDF / Word / PPT / 图片的文本提取或图文混排解析）、阅读链接、
    模型内容安全、用户元信息标记、会话标题、朗读回答（TTS）、语音输入（ASR）。
    - 三种协议都提供：Chat Completions `POST /chat/completions`、Responses `POST /responses`、
      Anthropic Messages `POST /anthropic/v1/messages`；官方要求用 `deepseek-flash`。
    - 联网工具是**服务端 tool**：请求里声明 `deepseek_web_search` / `deepseek_read_url`，结果以
      `server_tool_use` + `web_search_tool_result` / `web_fetch_tool_result` 内容块返回，下一轮原样回传。
      与 #45 的独立 Search / Fetch 是两条路，别混。
    - 开了联网工具 / `safety_check=high` / `title` 后，temperature、top_p、stop、seed 等由服务端接管；
      三种协议被忽略的参数清单不同，以官方表为准。
    - 对 Aris 的映射：联网工具会绑死 DeepSeek 且要回传结果块，破坏自有引擎池抽象 → 仍走 #45；
      文件输入涉及隐私与计费，知识库继续本地摄入；`safety_check` / `title` / 用户元信息个人项目用不上；
      TTS / ASR 留语音批次评估（TTS 可作 Edge TTS 后备，ASR 进 STT 候选）。
    - 结论：**v1.0 不接这套**；Chat Completions 本来就支持，另两种协议不必为它去适配。
47. **[v1.x] DeepSeek 平台 API（不属于「全家桶」）**：`GET /models`、`GET /user/balance`、
    FIM `POST /beta/completions`（Beta，仅非思考模式）、Files（上传 / 列出 / 查询 / 删除）、
    OCR `POST /v1/tools/ocr`。v1.x 先做 `GET /models`（补提供商管理的 fetch）与余额展示；
    FIM / Files / OCR 不进当前链路。
    **已核实（2026-11-13，官方 Models & Pricing）**：现行模型只有 `deepseek-flash`（V4.1-Flash-1017）
    与 `deepseek-v4-pro`（V4-Pro-0813），均 1M 上下文 / 384K 输出；`deepseek-flash` 支持 Vision。
    旧名 `deepseek-v4-flash` / `deepseek-v4-flash-vision-exp` **仍被接受但模型已下线**，请求由
    V4.1-Flash 承接、按 Flash 价计费。**种子已改为** `deepseek-flash` 且 `default_model` **留空**
    （运行期按提供方顺序取第一个可用模型）。

## 2026-11-17 新记：项目定义与待议

48. **[x] 项目定义用词（2026-11-17 定）**：把「赛博生命体」中的「体」去掉，统一为「**赛博生命**」。
    只改定义处（`AGENTS.md` §3、`docs/forAiDoc/Aris-Lyra.md`）；代码内 prompt / API 示例**保留旧词**，不改。
49. **开发代号（已定，2026-11-17）**：v1 整个开发周期（v0.4.6 起、v2.0 之前）= **跨越（Cross）**；
    **v1.0.0 本身就叫「跨越」**，不另起中版本代号。中版本代号从 **v1.1** 起，**各自版本开发周期开始时再议**、
    不提前预留名单。改 `AGENTS.md` §9 与 `docs/process/v1.0.0-plan.md` 头部。
50. **多角色同时运行（基本保留，只补全双工适配）**：2026-11-08 定案基本不动
    （独立会话 + 串行队列、音频不 ducking、互相注入、每角色绑模型），见
    `docs/process/v1.0.0-plan.md` §4.8。**WebChat 群聊暂不做、暂不设计（2026-11-17 定）**；
    消息平台群聊本来就不在本次范围。全双工适配**移出 v1.0**（2026-11-26），v1.x 再做，契约见
    `docs/process/v1.0.0-plan.md` §4.28；**本地双工同样 v1.x**，本地模型（chat / embedding / decision）
    见 §4.29 / `docs/process/v1/S5-local-inference.md`。
    **不为每个角色单独微调模型**：人格靠 prompt.md + per-session instructions，音色靠 voice / ref_audio。
    v1.x 本地双工选型备份：MiniCPM-o 4.5（真双工、无工具）、Gander / Realtime-Venus（需各自 backend，
    未验证）；Qwen3-Omni 有工具但非原生双工；Nemotron 真双工 + 工具待验证；MiniCPM-duplex 是 2024
    文本研究原型，不作运行时。
    **普通 chat 模型同样允许用户添加**；模型目录面向 chat / embedding / decision（本地 duplex 目录预留到 v1.x）。
51. **发布前补齐协作文档与模板（S14）**：`CONTRIBUTING.md` / `SECURITY.md` 正文、Issue / PR 模板；
    **CONTRIBUTING/SECURITY 时机已定 `S14`，正文程度 `S14` 再定；现在不知道怎么写，S14 根据 v1 实际开发 + 其他项目写；0 字节占位；不阻塞 `S1`–`S13`**；
    CODEOWNERS 与 Dependabot 按需要再定（个人项目可选）。流程本体（CI 三档、rulesets 必需检查、hooks、release 脚本）已具备，缺的只是文档与模板。

## 2026-11-26 新记：待商议

52. **[x] 设置项相关调整（`hidden` / `advanced` / `experimental`，2026-11-26 已定）**：三个可见性标记
    语义不重叠、**不合并**（`hidden` 永不显示 / `advanced` 危险数值默认隐藏、模块开关放出 /
    `experimental` 原 tab 可见 + 额外归「实验室」tab），落 S1 元数据、S8 消费；契约 §3.3。
    WebChat 是否能改设置随 WebChat 商议（`todolist.md` 50）。
53. **[x] WebChat 界面（2026-11-28 按开发者草图定）**：顶部 **No sessions**（拟人 + 单一会话，不回溯）；
    **消息流自己右侧 / Aris 左侧、非气泡**；**工具组 `Do something`**（调了什么工具 + 几次，错误工具红标题）；
    **思考档位 `thinking.efforts`（off/low/high/max，角色级）**；**输入区**：`+` 传图片/文件，大片空白 = 输入框，
    `Model` + 小字 `context percentage`（只展示），**点 `Model` 弹浮层 = 模型列表 + Thinking 分段**；
    **Send = 发送图标，Stop = 圆心正方形，点一下优雅、点两下强制**；**待发预览条**（流式期间、不限条数、
    **只显示 WebChat 自己的待发**、**Delete + 立即停止当前输出并发送**，**编辑留 v1.x**，**不是 steer**）；
    **WebChat 不改其它设置**（#49：只会话级快捷项，全局回 Dashboard）；**抄 DeepSeek Harness = 只抄界面 /
    交互 / 信息架构，不抄代码 / 组件 / 架构**（Jinja SSR 不改）；**空态 / 错误态 / 加载 / SSE 已按 `WEBUI.md` + §4.27 收敛，不再等图，不过度设计**。
    契约见 §4.1 / §4.4；**同一套 `chat.submit` 队列**，不是另起一个。
54. **[x] 时间感知功能（2026-11-26 已定）**：保留 `get_current_time` + `time_gap_minutes` 现有被动插入；
    新增 `chat.toml` `time_awareness_enabled`（默认 **false**）、`time_awareness_refresh_minutes`（默认 **30**）、
    `time_awareness_show_timezone`（默认 **false**）——开启后若最近一次「知道当前时间」超过 X 分钟，
    下一轮在末条 user 消息最前插一行 `[当前时间 … 周X]`（可加时区）；「知道时间」三个来源 =
    主动调工具 / 被动插时间 / 本注入，历史时间戳不算；注入只进请求副本、system 保持静态、不进历史；
    不做主动问候（那属 autorun）。契约见 `docs/process/v1/S6-message-content-model.md`（S6 已落地）。
55. **[x] 工具系统改造（2026-11-27 已定）**：`ToolSpec` 加 4 个字段 `concurrency_safe`(可选/不写串行) +
    `read_only` + `timeout_s` + `max_result_chars`；砍掉确认 / 破坏性 / 幂等 / 任务 / 排他；`http_request` 算写；
    统一 `ToolResult(ok/content/error_code/truncated)`；`tool_timeout_s`(120,`0`不限) +
    `tool_result_max_chars`(20000,`0`不限,`None`跟随全局)；**单工具失败不整轮失败 + 合成未执行 + 不触发 报错文案**；
    中断不回滚 + queued 不启动 + 每 call 补 tool 消息；**eager 四模式**（默认/原生/兼容/强兼，`wait|native|auto|manual`，
    **默认 `native`**，中文显示，`chat.toml eager`）；**eager 一开始执行 → 不切 fallback**；
    **并行实验性** `tool_call_concurrency=1` 默认串行 + `experimental`；默认串行 + **并行实验性**（**改 §3.9**）；
    写类串行 + 写关卡 + **按发出顺序回填** + `tool_call_concurrency`(`1`,`0`不限,`≥2`上限)；
    **并行实验性与普通项拆两项，不做 per-value 实验**；**全双工移出 v1**；
    **单工具失败不触发 报错文案**；**记忆维护串行不加锁**；**工具结果投影到语音 v1.x**。契约 §3.9 + S7。


## 2026-11-27 新记

56. **[x] import 检测扩大到整个项目（2026-11-28 已落地）**：新增 `tests/test_import_boundaries.py`（AST 扫绝对 + 相对 import），
    **禁止跨业务模块直接 import**；放行 `core` / `infra` / 组装根 `cli` / `serve` / **迁移登记**（`knowledge`/`memory`→`store`）
    / **运行时依赖注入**（`chat → behavior`）；**`serve` 只有 `cli` 入口与测试可 import**；
    `scripts/check.sh` 的 `pytest` 已包含（376 passed）。
57. **发版流程改革已定（2026-11-27）**，流程见 `docs/dev-flow.md` §6 与 `AGENTS.md` §8/§9：
    交付流程 = **提交版本发布 PR → 合并 → 提交 `main`→`develop` 合并回 PR → 合并 → 同步回 fork 仓库 → `git pull upstream`（或 `git pull`）→ push**；
    **人工润色 CHANGELOG** 固定一步；**不加** prepare workflow / release-gate / build-before-tag / dry-run workflow / nightly / 第三方 / 签名分离 / 双语 / 日历版本；
    **版本号**：纯数字 `X.Y.Z(.W)` + 三渠道 tag + 号码全线唯一 + 「跨越」+ `bump-version.sh` + `__version__` 唯一源（规则已定，见 `AGENTS.md` §9）；
    **推送与发版默认由开发者执行**，v1.0.0 开发期间特批 AI 可做（`AGENTS.md` §8）；**迁移兼容性 v1.0.0 后**。
    （后半条原文在「nightly /」处截断，按 `PROGRESS.md` 里同一件事的已收口条目补全。）


## 2026-12-01 新记

58. **[ ] 模型输入封禁词列表（v1.x，2026-12-01 定）**：**可开关、可配置**，发给模型前对
    （原文在此截断，待开发者补全。）

## 2026-12-12 新记

59. **[ ] 取消配置项切换（多配置档），归 S14**（2026-12-12 定）：砍掉多档切换机制（含默认档 normalconfig、active、随档/全局分流与设置页切换面），配置收回单套 config/*.toml；理由：为做切换耗费精力过大（normalconfig 之类概念与随档清单牵连全项目），至今仍带一堆问题，弊大于利。开工前需与开发者确认存量数据迁移口径（v1.0.0 前不保兼容的既定口径下直接清档或搬回根目录，二选一定）。

60. **[ ] 模型提示词的英文版本（顺 i18n）**：现在模型可见的提示词是中文常量（compact 摘要、事件抽取、两周记等）。计划随 i18n 提供英文版本（按语言选择提示词，而不是翻译用户文案）；S14 的 i18n 收口时一并评估，不改 `t()` 的用户可见文案体系。

61. **[ ] 待议:人物卡是否改成「身份优先的多路由聚合」**(来自参考插件 `tmp/plugin-private-companion` 的启发,只参考设计):现在一个人物实体可以有多个平台身份,但卡片仍是单行实体 + 一段印象。可选方向:按路由(platform / account / role)保存结构化上下文,卡片作为聚合视图(带 revision),显示名按「管理员名 > 当前平台名片 > 平台昵称」排序、别名有界。好处是来源清晰、跨平台聚合自然;代价是表结构与注入逻辑都要改。**v1 先按现状做**,是否加按 S14 前的实际使用决定。

62. **[ ] v1.x：测试基础设施进一步提速**（2026-12-21 记）：已修掉 SQLite 同步导致的 30 秒级慢用例（167.7s → 13.0s）。剩下的收益递减：① PG 测试复用已迁移 schema + 清表（约再省 1 分钟，要改多个测试 fixture）；② `pytest-xdist` 并行（最快，但共享 PG 的固定 cid 需要分组隔离，有引入不稳定测试的风险）；③ fixture 去重在减行数不省时间。等测试规模再涨或全量超过 ~5 分钟再动。
63. **[ ] v1.x：收口记忆模块里重复的小工具函数**（2026-12-21 记）：`_library_for` 4 份、`_commit` 2 份、`w_eff` 兜底 4 份、时间解析 3 份、token 估算 2 份。各 T 单独施工留下的，合并成一处共享 helper；不影响功能。
64. **[ ] 以后:把本地模型模块独立成「Aris Local Model Manager」**(2026-12-22 记,目标 v1.x 之后):单独项目、支持更多后端框架、与 Aris 本体经高效 IPC 联动。当前 `src/aris/inference` 先留在主仓按 S13 打包收口,不提前拆。
65. **[ ] v1.x：换 embedding 的重嵌后台化**（2026-12-22 记）：契约写「后台全量重嵌」，v1 先阻塞跑（持 instance.lock + 进度）；以后按 v1.x 的「快照锚点 + 失效即丢弃」预留改成后台任务。
66. **[ ] 待议:记忆查询的近期时间加权**(2026-12-22 记,做完 T16b 再商讨):检索重排目前是 `weight_lambda×rel + (1-weight_lambda)×norm(w_eff)`,再议是否显式加时间新鲜度项 / 调整窗口口径。先讨论再动代码。
67. **[ ] 待议:情绪加权**(2026-12-22 记,做完 T16b 再商讨):事件带 `mood` 七档预设,是否让情绪在检索 / 注入 / 衰减里加权(如强情绪事件更难忘)。先讨论再动代码。
68. **[ ] v1.0 发布后研究幂律衰减**(2026-12-23 记):人类遗忘数据更符合幂律(Wixted & Ebbesen 1991;Anderson & Schooler 1991),我们现在是固定半衰期的指数衰减。换形状要连同三档半衰期、关键/消失阈值、封顶一起重调,且要有真实使用数据,所以 v1.0 发布后再研究。
69. **[ ] v1.x：两周记生成稳定性**（2026-12-24 记）：构造 14 活跃天场景时，DeepSeek Flash 第一次成功写出两周记，第二次两轮都没调用 `memory_write_fortnightly_journal`（一直调不在白名单里的只读工具）。机制本身（轮末、节流、写工具、不建会话）已验证；下一步调提示词或重问策略，并用回归样例观察，不要靠单次运行下结论。

## 2026-12-26 新记

> 编号 4 空缺（原条目已不在），不复用。

70. **[x] S9 别名链路真机验收**（本地 Synapse `tmp/matrix-server/`）：自动入群、`m.direct` 私聊判定、
    入站显示名回填、别名簿重建、`send` 别名解析、图片附件落盘全部通过；
    过程中修掉别名簿对象被 `start()` 另建、matrix-nio 下载参数废弃两个真 bug（见 `docs/process/v1/S9-message-platform.md`）。
71. **[x] `ToolContext.trigger` 接线**：`chat.submit` 批次执行器取第一个 direct / mention 触发源快照，
    `ChatSession.ask` 经 `ToolContext(turn_id, trigger)` 传给 `loop.run`；`send_message` 的 `quote` 与来源别名回退
    已通过本地 Synapse 真机端到端验证（含 `m.in_reply_to`）。
72. **[x] platforms 别名簿按角色分账**：`PlatformsManager` 按 `cid` 建簿、只登记白名单房间；
    `send_message` 按 `ToolContext.cid` 选簿，跨角色别名不可解析。
73. **[x] 测试隔离**：连接池按 DSN 重建（数据目录 / 端口变化不串库）；conftest 在临时数据目录钉隔离端口，
    `pg` 用例显式钉真实运行端口，不再静默连默认 55432 真实库。
74. **[x] 全新库迁移**：`aris db migrate` 导入并登记全部 owner 迁移；`test_chat_history.py` 夹具自建 schema；
    顺带修掉 `knowledge:002` 回落到已退役 `store.embedding.get_provider()` 的残留。
75. **[x] `test_decision_timeout_comes_from_config` 偶发失败**：隔离 `load_providers`，
    避免 `get_settings` 缓存里的 `providers.toml` 路径导致 `_decision_same` 降级返回 `None`。
76. **[ ] 补 `alpha-v0.5.4`（S5a）与 `alpha-v0.6.1`（S6）的 changelog 归档**（2026-12-26 记）：
    tag 已打，`changelogs/` 里没有对应文件（S6 的条目并进了 0.6.2）。是否补写由开发者定。
