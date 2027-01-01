# 开发进度

> 只记**当前**状态与在手的事；**历史条目不在仓库内**（归 `docs/archive/` / commit）。
> 开工前先读本文件，再读 `todolist.md`（待办唯一真相源）与 `AGENTS.md` §10 路由。
> **彻底抛弃增量式文档**：只写当前有效结论，**不堆历史、不留 `~~已定~~` / 已被取代、不写原先…现在…**。

## 当前版本

`0.8.1.1`（tag `alpha-v0.8.1.1` 尚未打，develop 源码即 0.8.1.1；S11.1 发布为 `alpha-v0.8.1`，修复随 `beta-v0.8.1.1` 上 main）。上一个正式版是 `0.4.5.1`。
**「跨越」开发周期从 `alpha-v0.4.6` 起算**（v1.0.0 本身即「跨越」；中版本代号从 v1.1 起、各版本周期开始时再定，见 `AGENTS.md` §9）。

## 当前阶段

**v1.0「跨越」施工中：S1–S10.6 + S11.1 已完成；S11.2 / S11.3 未开工。** 施工顺序见 `docs/process/v1.0.0-plan.md` §5。
各批次的状态、发布与文档（文档都在 `docs/process/v1/`）：

| 批次 | 落地内容 | 发布 | 文档 |
|---|---|---|---|
| S1 | 基础：i18n、配置项元数据、工具开关、品牌、CMCB 三态 miss、serve 编排 | `alpha-v0.5.2`（S1–S3 合发） | `S1-foundation.md` |
| S2 | WebUI 外壳：三段式外壳、主题切换、三态原语、`/chat` 空壳、`/about` | `alpha-v0.5.2` | `S2-webui-shell.md` |
| S3 | 备份与恢复：`src/aris/backup/`、`aris backup`、`/backup` 页 | `alpha-v0.5.2` | `S3-backup.md` |
| S4 | 配置档（**已随 0.8.2 移除**，配置全平铺 `<data>/config/`） | `alpha-v0.5.3` | `S4-config-profile.md` |
| S5a | 存储总线化：连接池、`StoreUnavailable`、`store.ready`、外部 PG `pg_dump`、便携 PG 搬家检测 | `alpha-v0.5.4` | `S5a-store-pool.md` |
| S5b | 本地推理 `src/aris/inference/`（T1–T6 / T8–T10；T7 双工延后 v1.x）；真机验证 Granite R2 embedding（384 维 / 15 ms / 139 条每秒）、Qwen2.5-0.5B chat | `alpha-v0.6.0` | `S5b-inference.md`、`S5-local-inference.md` |
| S5.5 | 样式层换 UnoCSS（`@unocss/cli`，不引 Vite），补 `local-models` / `memory` / `message-platforms` 骨架页 | `alpha-v0.6.0.1` | `S5.5-webui-unocss.md` |
| S6 | 消息内容模型：内容块 schema、`chat_sessions` / `chat_messages`、会话状态机、入站管线与攒批、背压、时间感知、三层存储与 reindex、图片预处理 | `alpha-v0.6.1` | `S6-message-content-model.md` |
| S7 | LLM 连接：provider = connection、全局单链 fallback、三协议适配器、思考链回传、决策适配器、工具系统；填缝：CLI 拆分 | `alpha-v0.6.2` | `S7-llm-connection.md` |
| S8 | 设置页完整版：`config.items` 接入、界面内重启与重启编排、单实例锁 | `alpha-v0.6.3` | `S8-settings.md` |
| S9 | 消息平台（Matrix）：`src/aris/platforms/`、入站去重 / 门控 / 段头、`send_message` 工具；**别名链路已补接线，待真机验收** | `alpha-v0.6.4` | `S9-message-platform.md` |
| S10 | 记忆（AMS）与角色：full / lite 双后端、事件抽取、事实与人物卡、两周记、大会话时间轴、角色笔记、注入四块、CLI 与 WebUI 三页、多角色隔离 | `alpha-v0.8.0` | `S10-memory-character.md`；契约 `docs/forAiDoc/MEMORY.md` |
| S10.5 | MMCB（类型化总线）迁移、全仓 mypy、MCP 并入 behavior、`inference.chat` 补全、微信 ClawBot（核心文本链路）、平台 `/#model` 与 `/#` 三端分治 | `alpha-v0.8.0.1` | `S10.5-mmcb.md` |
| S10.6 | 重资源三档启动策略（`always` / `on_demand` / `lazy`，默认按需）与 lazy 入队等待 | `alpha-v0.8.0.2` | `S10.6-startup-modes.md` |
| S11.1 | skills zip 后端导入（§4.14）+ 启动兜底（`on_demand` lazy 兜底、PG 来源诊断与便携安装按钮） | `alpha-v0.8.1`（修复随 `beta-v0.8.1.1` 上 main） | `S11.1-skills-zip.md` |
| S11.2 | 决策门控（§4.12）+ autorun（§4.11）+ 平台 `decision_batch` 接线 | 施工中（前置去档批随 `alpha-v0.8.2` 发） | `S11.2-decision-autorun.md` |
| S11.3 | 知识库二期（多库 / PDF / 混合检索） | 未开工 | `S11.3-knowledge-v2.md` |
| S12 | WebUI 大修与收口（WebChat、htmx 试点、autorun 任务页、KB / skills 页面、关于页 / 版本检测 / 彩蛋） | 未开工 | `S12-webui.md` |
| S13 | 打包与分发（后端 + WebUI；Arch / deb / Gentoo、首启流程、外部组件分发） | 规划中，等 S11 后端与 S12 WebUI 收口完成 | `S13-packaging.md` |
| S14 | i18n 收口、公开与 `v1.0.0` 正式发布 | 未开工 | `S14-i18n-public.md` |

## 在手 / 待商议

- S11.2 施工中（分支 `feat/decision-autorun`）：T1 决策基座、T2 平台 decision_batch 接线已完成；T3 autorun 数据层与迁移已加依赖（tzlocal + APScheduler 3.11.4），明天续写；先行去档批已合 develop 并随 `alpha-v0.8.2` 发。S11.3 未开工；GUI 已移出 Aris-Lyra 本体（独立项目 / 外部客户端），本仓不保留 GUI 计划。
- **明天开工先提醒开发者启动 `ollama serve`**（d1 决策模型真机冒烟前置）。
- 其余待办与待商议只记在 `todolist.md`，这里不复制。

## 质量基线

`bash scripts/check.sh` 全绿（含真 PG + 真 embedding）：1893 passed / 2 skipped / 9 deselected（live 默认排除），ruff + mypy 全绿；全量约 6 分 51 秒。

## 已收口（当前有效；完整契约在对应文档，这里不重复）

- **设置项元数据**：`hidden` / `advanced` / `experimental` 三标记不合并；**`experimental` → 实验室 tab**；**`apply=hot` 只真提供 `reload()`**；**`Item(experimental=true)`**；`MEMORY.md` 记忆键 `advanced` 隐藏（S10）。
- **LLM 连接**（§4.2 / `LLM-PROVIDER-MGMT` / `S7`）：**provider=connection 单层**；`api_format`（`openai_chat`/`openai_responses`/`anthropic_messages`/`systemone`/`openai_decisions`/`local`）；**引用 `provider/model`**；id 不可改；**全局单链 fallback**（占位→重试一次→链→停）；**已输出/已执行工具后不切换**；**默认模型必配**；**`openai_live` v1.x**；**旧 `providers.toml` 不迁移**；**`chat.max_tokens` 全局**；**思考链响应驱动协议续接**（§4.3.1）。
- **工具系统**（§3.9）：`ToolSpec` 加 `concurrency_safe`(可选/不写串行)+`read_only`+`timeout_s`+`max_result_chars`；统一 `ToolResult`；`tool_timeout_s=120`/`tool_result_max_chars=20000`（`0`不限,`None`跟随全局）；**eager 四模式 `wait|native|auto|manual` 默认 `native`**；**并行实验性** `tool_call_concurrency=1`（`experimental`,`1`,`0`不限,`≥2`）；**默认串行 + 写串行 + 写关卡 + 按序回填**；**单工具失败不发报错文案**；**eager 后不切 fallback**；`ToolCallAssembler`。
- **报错文案**（§4.27⑬）：**本轮无法完成**向来源发一句；**`llm_error_mode` `off`/`raw`(原始错误)/`auto`(AstrBot `llm_error_messages` 映射摘要 + `noProvider`... + 角色优先)/`custom`(我们自己的)**（默认 `custom`+`"help"`）；**角色 `character.toml error_text`（不同角色语气）> `settings.llm_error_text`**；**单工具失败/后台维护/启动/门控/掉线/`queue_full` 不在范围**。
- **serve**（`SERVE`）：**单实例 `<data>/state/instance.lock` `flock`**（不写 pid/不删/自动释放/不依赖 PG；`serve`/`aris web` 持锁，`aris tui` 退内存，短命令不参与）；**三档 `fatal`/`required`/`optional` + 四态**；退出码 `0/1/2/130`；**收尾**；**`needs` 只排序**；**WebUI 端口 fallback + `webui.json`**；`aris web` 同锁；`os.execv` 交接 fd。
- **会话状态机**（§4.27）：`chat_sessions.status=active|closed`；每 `cid` 唯一 active（部分唯一索引）；`/#new-s` 与空闲轮换一个事务；**执行时解析 active**；**`session_stale`**；**active 丢失自动重建 + error + WebUI 标记，不发报错文案**；**当前会话不可删**；`chat.session_idle_hours`(24,上限120)。
- **命令 / 控制项**：`/#` 本体独立（`chat/commands.py` 只放三端共用语法），**通用控制动作**（`new-s`/`new`/`model`）在 `chat.queue.CONTROL_ITEMS` + `chat.submit.control_reply`；**三端各自实现专属 `/#` 与帮助**：TUI（调试手段）`chat/tui_commands.py` 管 `/#clear`、`/#quit`/`/#exit` 与终端交互提示，消息平台 `platforms/commands.py` 管平台帮助与入口，WebChat 管自己的 `/#`（S12）；**互不复用 TUI 帮助**。`/#new`=手动 compact、`/#new-s`=新会话；移除 `/new`/`/#reset`/`/#stop`；**`/#stop` 不做**，WebChat 按钮/新消息顶掉；**改会话状态走队列**，**先冲刷再独立执行；命令不进历史；`/#new-s` 不确认**。
- **背压**：`queue_max_messages=200` 丢最旧 + `queue_overflow_preview_*`；`chat.queue.status` + WebUI QueueDock。
- **时间感知**（§4.27）：`time_gap_minutes`(10,0关)；**`time_gap` 改 `[当前时间 … 周X]` 格式**；**`time_awareness_*`**（`enabled=false`,`refresh_minutes=30`,`show_timezone=false`；最近 X 分钟无时间信息 → 下一轮末条 user 最前 `[当前时间 … 周X(+tz)]`；三来源；不进历史；不做主动问候）；**记忆 `[YYYY-MM-DD HH:MM]` 过去时间**；`get_current_time` 返回并保留；S6。
- **CLI 拆分**（S7 填缝，已落地）：**`aris/cli/` 独立顶层包、不放 `core/`、不做可开关模块**；`parser`/`main`/`commands/*`；**`--version`(唯一源)+`--help`**；`aris.cli:main`。
- **发版改革**（`docs/dev-flow.md` §6 + `AGENTS` §8/§9）：release.sh→人工润色 CHANGELOG→release PR→auto-merge→tag→main→develop PR→合并→同步回 fork；**人工润色固定一步**；`release-check`；**不加** prepare workflow/release-gate/build-before-tag/dry-run workflow/nightly/第三方/签名分离/双语/日历版本；**版本号**：纯数字 `X.Y.Z(.W)`+三渠道 tag+号码全线唯一+「跨越」+`bump-version.sh`+`__version__` 唯一源；**推送与发版默认由开发者执行**，v1.0.0 开发期间特批 AI 可做（`AGENTS` §8）；**迁移兼容性 v1.0.0 后**。
- **WebChat**（§4.1，S12）：Jinja SSR 不改；**No sessions**（拟人+单一会话不回溯）；**非气泡自己右/Aris 左**；**`Do something` 工具组+错误红标题**；**`thinking.efforts` 角色级**；**输入区 `+`+输入框+`Model`+`context percentage`+Model 浮层**；**Send/Stop(优雅/强制)**；**QueueDock 待发条（不限/只自己/Delete+立即停止当前输出并发送，编辑 v1.x，不是 steer）**；**WebChat 不改其它设置**；**抄 DeepSeek Harness=只抄界面不抄架构**；**空态/错误态/加载/SSE 已收敛不等图**；**同一 `chat.submit`**；**开发者草图已给 + root 截图已移 `docs/process/assets/webui-2026-11-28/`**。
- **记忆 / AMS**（`MEMORY.md`，**当前契约**）：**`Memorate`**；**不加锁 + 串行队列**；compact + 事件抽取 + **两周记（fortnightly journal）**；**`memory_write_events` 仅事件抽取**；**两周记只读 + `memory_write_fortnightly_journal`(只在该会话，必须调用，没调用提醒，读了但没写 vs 调用失败分开，**多次=完全覆盖**，不是事件/新事实，主进程一事务 `kind=fortnightly_journal`)**；**v1 不开放模型主动写事件/新事实**；**记忆写工具串行**；记忆键 `advanced`；**AI 改 `MEMORY.md` 需开发者批准**。
- **全双工**：**v1.0 不做**；只留 `full_duplex` 能力名 + `FullDuplexAdapter` 文档；`openai_live` 加载器拒绝；§4.28 v1.x；**v1.0 不做 STT/TTS**（Edge TTS v1.x 语音批次；STT 待选型 v1.x）。
- **本地模型体系 `inference`**（`S5-local-inference.md` + `S5b-inference.md` + §4.29）：**`inference` 不是只为 embedding**（chat + embedding + decision + worker + `inference.backends` + `inference.embed` + `<data>/models`/`<data>/runtime`）；向量与文本计算都在 worker，不进主进程；**开工前必读 `S5`**。
- **决策模型不是 LLM**：单独 `decision provider`；`systemone/openai_decisions/local decision`；不是 `openai_chat`/`openai_responses`/`anthropic_messages`；不是 `default_model`/chat fallback/`llm_error`/`thinking`/`openai_live`；不调工具不流式不生成文本；no fallback to LLM；**§4.12 `S5` `S7` `S11`**；不以存在决策模型为前提。
- **embedding**（§4.6/§4.29 + `EMBEDDING.md` + `S5b`）：**本地 `inference`，推荐 `granite-embedding-97m-multilingual-r2`（Granite R2，384，Apache-2.0）**；不锁死单一模型、不定死维度（维度来自模型元信息）；换 embedding 走影子表重建 + 原子切换；旧库不迁移（v1.0.0 前）。
- **knowledge**（`KNOWLEDGE-BASE.md` + S11）：`memory→总线→store`；**不做独立 skill**（`knowledge_search` 普通工具）；**每文档一事务 + embedding 移出 + 文档级继续/环境级中止 + 不建状态列/不续传 + `ensure_index` 不连坐 + CLI `failed`→1 + Ctrl-C 130**；**store 池**（`pool_min=1/max=8/timeout=5`、`check_connection`、`StoreUnavailable`、`store.ready`）。
- **store**（§3.7 + S5a）：**总线化 `store.connect` 池化上下文**；**`StoreUnavailable`**；**`store.ready`**；**迁移 `register` + commit**；**PG 19 + pgvector 1.0.0 + micromamba 精确钉**（pgvector 走源码编译，版本钉变更后自动升级，见「阻塞」）；`store` 不认业务语义。
- **import 边界守门**：`tests/test_import_boundaries.py`；**禁跨业务模块直接 import**；放行 `core`/`infra`/组装根 `cli`/`serve`/`config_registry`/迁移登记/运行时注入；`serve` 仅 `cli`/测试；相对导入逐条真实解析；**mypy 范围随 S10.5 扩到全仓 `src/aris`**。
- **i18n / 文案**：`t()` `zh-CN` 兜底，CLI 中英双语；**用户可见文案不硬编码**；**对外文案 `branding.py`**；**文案不做人味**。
- **配置**：`<data>/config/` 全平铺 + seed（配置档已移除）；**扁平键不做预设**；**CLI 只读，改配置不加写命令**。
- **文档**：**`AGENTS > forAiDoc > PROGRESS/todolist`**；**`docs/forAiDoc` 只契约**；**状态→PROGRESS、待办→todolist、过程→archive**；**彻底抛弃增量式文档**；**`MEMORY.md` AI 改需批准**；**`README`/`Aris-Lyra.md` 要开发者同意**。

## 功能开工前

- **重大功能开工前停下来告诉开发者，不是每个小改动都问**：`WebUI`/`memory`/`S1-S14`/`Sx`/`WebChat`/`decision`/`S5`/`S9`/`S13`/`S14` 先读契约 + 说清计划 + 等确认；trivial / 无争议文档清理 / 小修 / 跑测试不重复打断。

## 阻塞

- **S13（发布前必须定）**：pgvector 的分发方式。conda-forge 最高只到 0.8.6 且 libpq 约束排除 PG 19，开发期走源码编译
  （需 git / make / gcc，全新环境实测可跑通）；决策规则见 `docs/process/v1/S13-packaging.md` §4.1——优先等上游二进制，S13 开工时还没有就自建各平台产物。
- **S14**：`CONTRIBUTING.md` / `SECURITY.md` 正文（`S14` 唯一收尾硬阻塞，发布前；**不阻塞 `S11`–`S13`**；时机 `S14`，正文程度 `S14` 再定，**现在不知道怎么写，S14 根据 v1 实际开发 + 其他项目写**；0 字节）。
