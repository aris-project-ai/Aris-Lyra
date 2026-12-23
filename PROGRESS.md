# 开发进度

> 只记**当前**状态与在手的事；**历史条目不在仓库内**（归 `docs/archive/` / commit）。
> 开工前先读本文件，再读 `todolist.md`（待办唯一真相源）与 `AGENTS.md` §10 路由。
> **彻底抛弃增量式文档**：只写当前有效结论，**不堆历史、不留 `~~已定~~` / 已被取代、不写原先…现在…**。

## 当前版本

`0.6.4`（tag `alpha-v0.6.4`，alpha 开发通道；S9，2026-12-07 发布）。上一个正式版是 `0.4.5.1`。
**`S9` 已完成并发布 `alpha-v0.6.4`（2026-12-07）**：消息平台 Matrix —— platforms 模块（contract/config/state/registry/manager/aliases/inbound/gating/tools/dedup/migrations）+ Matrix 适配器 8 文件 + owner 线程 manager（六档状态机/退避/出站队列/账号隔离）+ 入站门控 + send_message 工具 + 去重表 + WebUI 消息平台页。**真机端到端全通**（connected → 工具发送 → 服务端确认 → 停机）。
**「跨越」开发周期从 `alpha-v0.4.6` 起算**（v1.0.0 本身即「跨越」；中版本代号从 v1.1 起、各版本周期开始时再定，见 `AGENTS.md` §9）。
**`Sx` ↔ 版本号**：S1 `alpha-v0.5.0` … S13 `alpha-v0.9.0`，S14 `v1.0.0`（见 `v1.0.0-plan.md` §9.2）。

## 当前阶段

**S10 前整顿已完成（2026-12-08）**，七条线全部收口：

- **文档重构**：plan 从 3552 行降到 1710 行，契约正文下沉到 `Sx`（标题保留作指针，交叉引用不断链）；
  新建 S10 / S11 / S12 / S14 四份 `Sx` 承载原本无归属的 8 个章节；v1.x 内容并入 §4.22；
  新增 §2.1 **需求覆盖表**（39 行：章节 / 归属 / 判定 A·B·C / 状态）。逐行比对确认搬迁零丢失。
- **S9 接线修复**：`ModulesConfig` 缺 `platforms` 开关、`PlatformsManager._config` 从未赋值、
  `send_message` 从未进工具面（`platforms.ai_tools` 缺失）、段头未接线、`expects_reply` 无人赋值。
- **S7 欠账补齐**：思考档位 `thinking.efforts` / `off_supported`（原样透传）、报错文案四态
  （`off`/`raw`/`auto`/`custom`，含脱敏）、`/#model` 会话级切换、搜索引擎注册表 + 搜索顺序页、
  移除 `models.dev`。
- **结构化 `ToolContext`**：用业界同构做法（OpenAI Agents SDK `RunContextWrapper`）取代
  「工具拼字符串反查全局」；`send_message` 的 target 回退、quote、每轮护栏都从它取值。
- **C 类真模型测试**：新增 `tests/live/`，**默认 skip、不进 `check.sh`**，`ARIS_LIVE=1` 才跑。
  本机 Ollama + MiniCPM5 2B 实测：工具调用（该调时调、不该调不调）、思考档位 off/high/None 三档全通。
- **本地无鉴权端点**：`api_key_env` 为空视为无鉴权（Ollama / LM Studio / vLLM），修掉了
  「本地端点连不上」的硬缺陷。
- **路径写法统一**：53 处文档字符串 / 注释的 `data/xxx` → `<data>/xxx`；代码里本就无硬编码路径。

**质量基线**：`bash scripts/check.sh` 全绿（含真 PG）—— 1354 passed / 10 skipped / 9 deselected（live 默认排除），
ruff + mypy 全绿；S10 全部完成（T20 验收通过，未发版）。

**v1.0「跨越」开发周期已启动**，**开工前准备已收口**：模块特有细节、用户可设置项、开发者输入定案，
S1–S14 施工顺序已重评（顺序不变，只补批次内容，见 `v1.0.0-plan.md` §5）。
**`S1` 已完成**（2026-11-29）：T6 验收 → T2 i18n → T1 配置项元数据 → T3 工具开关 → T4 品牌 → T7 CMCB 三态 → T8 serve。
**`S2` 已完成**（合并 `e62d1ff`）：Tailwind v4 + daisyUI 5 + Alpine 管线、三段式外壳、主题切换、三态原语、`/chat` 空壳、`/about`；文档 `docs/process/v1/S2-webui-shell.md`。
**`S3` 已完成**（`alpha-v0.5.2`）：`src/aris/backup/`、`aris backup` CLI、`/backup` 页面；文档 `docs/process/v1/S3-backup.md`。
**`S4` 已完成**（`alpha-v0.5.3`）：`src/aris/infra/profile.py`、`active` 解析、随档/全局路径分流、`aris config profile`；文档 `docs/process/v1/S4-config-profile.md`。
**`S5` 已完成并发布 `alpha-v0.6.0`**（2026-12-02）：

- **S5a**：连接池 + `StoreUnavailable` + `store.ready` + 外部 PG `pg_dump` + 便携 PG 搬家检测；文档 `S5a-store-pool.md`。
- **S5b**：`src/aris/inference/` 全套（T1–T6 + T8 / T9 / T10，T7 双工延后 v1.x）；
  真机验证：Granite R2 embedding（384 维 / 15 ms / 139 条每秒）、Qwen2.5-0.5B chat（首 token 0.86 s、取消 20 ms）；
  文档 `docs/process/v1/S5b-inference.md`。
- 已合并回 `develop`、bump `0.6.0`、打 tag `alpha-v0.6.0`，`origin` 与 `upstream` 均已推送。
**`S5.5` 已完成并发布 `alpha-v0.6.0.1`**（2026-12-02）：样式层从 Tailwind v4 + daisyUI 5 一次性换成 UnoCSS，不留兼容层；工具链换成 `@unocss/cli`（不引 Vite），27 个模板全部改写，新增 `local-models` / `memory` / `message-platforms` 三个骨架页，删掉 `/models` 死链；`app.css` 从 85.5 KB 降到 37.2 KB（gzip 7.4 KB）；文档 `docs/process/v1/S5.5-webui-unocss.md`。
**`S6` 已完成（2026-12-04）**：消息内容模型 —— 内容块正典 schema（`content` 唯一文本真值 + `blocks` 资源索引 + 思考链两列）、
`chat_sessions`/`chat_messages` 两表（部分唯一索引强制每 cid 唯一 active）、会话状态机（轮换 / 自愈 / session_stale / store 降级内存）、
入站管线（攒批三路径：空闲空缓冲即时发车 / 执行中缓冲排队 / 轮末先清已封批；控制项冲刷；`chat.submit` 契约 reason 全覆盖）、
入口背压（丢最旧 + 预览 + 溢出系统块，审计只记条数）、时间感知注入（只进请求副本）、
三层存储（JSONL 留档 32 MiB 切分 / PG 双写 §4.27⑩ 失败语义 / reindex 完整版：正向重放 + 反向补写 + 损坏检测 + instance.lock 守卫）、
图片预处理与发送投影（send_original 两态 / 转述缓存 / assistant 图块不进请求）。
发布 `alpha-v0.6.1`（待推送）。文档 `docs/process/v1/S6-message-content-model.md`。
填缝车道：单实例文件锁、知识库摄入改造、CLI 拆分。
**`S10` 已完成（T1–T21，2026-12-24）**：T1 模块登记 / T1b 配置 / T2 库元信息 / T3 逐库迁移 / T4 衰减
纯函数 / T5 full 后端 / T6 lite 后端 / T7 检索五步（含 migration 009 的 entries 检索支撑）/ T8 注入四块（含人物块选卡与槽位投影渲染、按库打开后端、只进请求副本）/ T8b `chat.history.read` / T9 事件抽取与维护工具面 / T10 阈值 compact / T11 两周记（轮末事件入口 + 专用工具集）/ T12 事实层与人物卡写入侧（实体消歧、合并、身份、事实更正、主对话工具）/ T13 角色笔记（每角色独立 SQLite + 4 个常驻工具）/ T14 大会话聚类（1D 最大间隔切分 + 代际标记按需重算）/ T15 工具面收编（兜底检索、随机回忆、昵称提示）/ T16 角色系统（两文件布局、cid 校验、生命周期、平台绑定现算、每角色模型、记忆库绑定读取）/ T16b 换 embedding 影子重建 + full ↔ lite 互转 / T16.5 记忆库级快照(部分备份) / T17 CLI 收口(aris memory / aris character) / T18 WebUI(/memory /history /characters,读写经总线,lite 不依赖 PG) / T19 多角色隔离(维护作用域与两周记节流按 cid 分键、每 cid 管线与会话) / T21 测试成本口径(pg / embedding / 回归 marker、CI 分档、抽取回归样例骨架) / T20 总验收(DoD + AGENTS 核验；live 9 passed；修复 12 项验收缺陷)。
文档 `docs/process/v1/S10-memory-character.md`，契约以 `MEMORY.md` 为准。
**在手 / 待商议**：见 `todolist.md`；**文档整顿 `open1/open2` done + `v1plan split` + `§5.4/§7` + no-increment + link/check**；`MEMORY`/`S5`/`S9`/`S10`/`WebUI` 等功能 `Sx`、`S14` 另定；不在 `PROGRESS` 复制 `todolist`.

### 已收口（当前有效；完整契约在对应文档，这里不重复）

- **S1–S14 施工**：顺序不变；**`v1.0.0-plan.md` §5**；**`§5.4/§7` 收空 + no-increment + `S14` `S14` + `todolist`**；**`CONTRIBUTING`/`SECURITY` S14**；**CLI 拆分 S1 后**。
- **设置项元数据**：`hidden` / `advanced` / `experimental` 三标记不合并；`S1`/`S8`；**`experimental` → 实验室 tab**；**`apply=hot` 只真提供 `reload()`**；**`Item(experimental=true)`**；`MEMORY.md` 记忆键 `advanced` 隐藏（`S10`）。
- **LLM 连接**（§4.2 / `LLM-PROVIDER-MGMT` / `S7`）：**provider=connection 单层**；`api_format`（`openai_chat`/`openai_responses`/`anthropic_messages`/`systemone`/`openai_decisions`/`local`）；**引用 `provider/model`**；id 不可改；**全局单链 fallback**（占位→重试一次→链→停）；**已输出/已执行工具后不切换**；**默认模型必配**；**`openai_live` v1.x**；**旧 `providers.toml` 不迁移**；**`chat.max_tokens` 全局**；**思考链响应驱动协议续接**（§4.3.1）。
- **工具系统**（§3.9 / `todolist` 52）：`ToolSpec` 加 `concurrency_safe`(可选/不写串行)+`read_only`+`timeout_s`+`max_result_chars`；统一 `ToolResult`；`tool_timeout_s=120`/`tool_result_max_chars=20000`（`0`不限,`None`跟随全局）；**eager 四模式 `wait|native|auto|manual` 默认 `native`**；**并行实验性** `tool_call_concurrency=1`（`experimental`,`1`,`0`不限,`≥2`）；**默认串行 + 写串行 + 写关卡 + 按序回填**；**单工具失败不发报错文案**；**eager 后不切 fallback**；`ToolCallAssembler`；S7 T2.5；S1/seed/AGENTS/CMCB 同步；**已落地（2026-12-05）**。
- **报错文案**（§4.27⑬）：**本轮无法完成**向来源发一句；**`llm_error_mode` `off`/`raw`(原始错误)/`auto`(AstrBot `llm_error_messages` 映射摘要 + `noProvider`... + 角色优先)/`custom`(我们自己的)**（默认 `custom`+`"help"`）；**角色 `character.toml error_text`（不同角色语气）> `settings.llm_error_text`**；`llm_error_message`→`llm_error_text`；**单工具失败/后台维护/启动/门控/掉线/`queue_full` 不在范围**；**`S9`**。
- **serve**（§SERVE）：**单实例 `<data>/state/instance.lock` `flock`**（不写 pid/不删/自动释放/不依赖 PG；`serve`/`aris web` 持锁，`aris tui` 退内存，短命令不参与）；**三档 `fatal`/`required`/`optional` + 四态**；退出码 `0/1/2/130`；**收尾**；**`needs` 只排序**；**WebUI 端口 fallback + `webui.json`**；`aris web` 同锁；`os.execv` 交接 fd。
- **会话状态机**（§4.4）：`chat_sessions.status=active|closed`；每 `cid` 唯一 active（部分唯一索引）；`/#new-s` 与空闲轮换一个事务；**执行时解析 active**；**`session_stale`**；**active 丢失自动重建 + error + WebUI 标记，不发报错文案**；**当前会话不可删**；`chat.session_idle_hours`(24,上限120)。
- **命令 / 控制项**：`/#` 统一（`/#new`=手动 compact，`/#new-s`=新会话；移除 `/new`/`/#reset`/`/#stop`；**`/#stop` 不做**，WebChat 按钮/新消息顶掉）；**改会话状态走队列**（`/#new-s`/`/#new`/`/#model`/`/#name`）；**`/#help`/`/#sid`/`/#stats` 直接答**；**先冲刷再独立执行；命令不进历史；`/#new-s` 不确认**。
- **背压**：`queue_max_messages=200` 丢最旧 + `queue_overflow_preview_*`；`chat.queue.status` + WebUI QueueDock。
- **时间感知**（§4.4）：`time_gap_minutes`(10,0关)；**`time_gap` 改 `[当前时间 … 周X]` 格式**；**`time_awareness_*`**（`enabled=false`,`refresh_minutes=30`,`show_timezone=false`；最近 X 分钟无时间信息 → 下一轮末条 user 最前 `[当前时间 … 周X(+tz)]`；三来源；不进历史；不做主动问候）；**记忆 `[YYYY-MM-DD HH:MM]` 过去时间**；**`get_current_time` 返回**；`get_current_time` 保留；S6。
- **CLI 拆分**：**`aris/cli/` 独立顶层包、不放 `core/`、不做可开关 CMCB 模块**；`parser`/`main`/`commands/*`；**`--version`(唯一源)+`--help`**；`aris.cli:main`；S1 后纯搬运；**契约已定、未实现**。
- **发版改革**（≈ AstrBot 量级，不抄 Ruff 基础设施级；`docs/dev-flow.md` §6 + `AGENTS` §8/§9）：**release.sh→人工润色 CHANGELOG→release PR→auto-merge→tag→main→develop PR→合并→同步回 fork→git pull upstream/git pull→push**；**人工润色固定一步**；`release-check`；`fetch-depth:0` 按需；**不加** prepare workflow/release-gate/build-before-tag/dry-run workflow/nightly/第三方/签名分离/双语/日历版本；**版本号**：纯数字 `X.Y.Z(.W)`+三渠道 tag+号码全线唯一+「跨越」+`bump-version.sh`+AI 不发版不 push+`__version__` 唯一源+**迁移兼容性 v1.0.0 后**；**版本号规则另议**。
- **WebChat**（§4.1 + `todolist` 50）：Jinja SSR 不改；**No sessions**（拟人+单一会话不回溯）；**非气泡自己右/Aris 左**；**`Do something` 工具组+错误红标题**；**`thinking.efforts` 角色级**；**输入区 `+`+输入框+`Model`+`context percentage`+Model 浮层**；**Send/Stop(优雅/强制)**；**QueueDock 待发条（不限/只自己/Delete+立即停止当前输出并发送，编辑 v1.x，不是 steer）**；**WebChat 不改其它设置**；**抄 DeepSeek Harness=只抄界面不抄架构**；**空态/错误态/加载/SSE 已收敛不等图**；**S11 渲染**；**同一 `chat.submit`**；**开发者草图已给 + root 截图已移 `docs/process/assets/webui-2026-11-28/`**。
- **记忆 / AMS**（`MEMORY.md`，**当前契约**；`memory/` S10 已完成）：**`Memorate`**；**不加锁 + 串行队列**；compact + 事件抽取 + **两周记（fortnightly journal）**；**`memory_write_events` 仅事件抽取**；**两周记只读 + `memory_write_fortnightly_journal`(只在该会话，必须调用，没调用提醒，读了但没写 vs 调用失败分开，**多次=完全覆盖**，不是事件/新事实，主进程一事务 `kind=fortnightly_journal`)**；**v1 不开放模型主动写事件/新事实**；**记忆写工具串行**；记忆键 `advanced`；**AI 改 `MEMORY.md` 需开发者批准**。
- **全双工**：**v1.0 不做**；只留 `full_duplex` 能力名 + `FullDuplexAdapter` 文档；`openai_live` 加载器拒绝；§4.28 v1.x；**v1.0 不做 STT/TTS**（Edge TTS v1.x 语音批次；STT 待选型 v1.x）。
- **本地模型体系 `inference` + embedding**（`S5-local-inference.md` + §4.29 + `EMBEDDING.md`）：**`inference` 不是只为 embedding**（chat + embedding + decision + worker + `inference.backends` + `inference.embed` + `local/<model>` + `<data>/models`/`<data>/runtime`）；**`store/embedding` Bekko provider 退役→`inference`**；**当前 Bekko，将要被 Granite R2 取代，不锁死单一模型；不定死 384；`S1`/`S5` 对齐**。**开工前必读 `S5`**。**`v1.0.0-plan` 拆分并入文档整顿**。
- **决策模型不是 LLM**：单独 `decision provider`；`systemone/openai_decisions/local decision`；不是 `openai_chat`/`openai_responses`/`anthropic_messages`；不是 `default_model`/chat fallback/`llm_error`/`thinking`/`openai_live`；不调工具不流式不生成文本；no fallback to LLM；**§4.12 `S5` `S7` `S11`**；不以存在决策模型为前提。
- **embedding**（§4.6/§4.29 + `EMBEDDING.md` + `S5`）：**本地 `inference`；推荐 `granite-embedding-97m-multilingual-r2`（Granite R2，384，Apache-2.0）取代 Bekko a25m；不锁死单一模型；`granite-embedding-311m-multilingual-r2`@384；取消冷侧 BGE-M3；旧库本机直接删；删表重建；影子表+原子切换保留；迁移兼容性 v1.0.0 后；代码 `BEKKO_A25M` 之后改**。
- **knowledge**（`KNOWLEDGE-BASE.md` + S12）：`memory→总线→store`；**不做独立 skill**（A3；`knowledge_search` 普通工具）；**每文档一事务 + embedding 移出 + 文档级继续/环境级中止 + 不建状态列/不续传 + `ensure_index` 不连坐 + CLI `failed`→1 + Ctrl-C 130**；**store 池**(`pool_min=1/max=8/timeout=5`,`check_connection`,`StoreUnavailable`,`store.ready`,`pool`...);**S6...**。
- **store**（§3.7 + S5）：**总线化 `store.connect` 池化上下文**；**`StoreUnavailable`**；**`store.ready`**；**迁移 `register` + commit**；**PG 18.6 + pgvector 0.8.6 + micromamba 精确钉**（S1 保 17/0.8.1，S5 切 + 重建 `<data>/pgdata`）；`store` 不认业务语义。
- **import 边界守门**：`tests/test_import_boundaries.py`；**禁跨业务模块直接 import**；放行 `core`/`infra`/`cli`/`serve`/迁移登记/运行时注入；`serve` 仅 `cli`/测试；**不扩 mypy**；**`scripts/check.sh` 全绿**。
- **i18n / 文案**：`t()` `zh-CN` 兜底；S1 全填；**v1 zh-CN**；**用户可见文案不硬编码**；**对外文案 `branding.py`**；**文案不做人味**。
- **配置**：`<data>/config/` + seed；**扁平键不做预设**；**`S4` 前不新增随档模块配置文件**；**改配置 CLI 不加写命令**；`settings` `memory`...
- **文档**：**`AGENTS > forAiDoc > PROGRESS/todolist`**；**`docs/forAiDoc` 只契约**；**状态→PROGRESS、待办→todolist、过程→archive**；**彻底抛弃增量式文档**；**`MEMORY.md` AI 改需批准**；**`README`/`Aris-Project.md` 要开发者同意**；**全面消除歧义 + 开工前文档重整**；`docs/dev-flow.md` 已改发版。

## 功能开工前

- **重大功能开工前停下来告诉开发者，不是每个小改动都问**：`WebUI`/`memory`/`S1-S14`/`Sx`/`WebChat`/`decision`/`S5`/`S9`/`S13`/`S14` 先读契约 + 说清计划 + 等确认；`open2`/`S1`；trivial/no-increment/小修/测试不重复打断。

## 阻塞

- （当前无阻塞。）
- **S14**：`CONTRIBUTING.md` / `SECURITY.md` 正文（`S14` 唯一收尾硬阻塞，发布前；**不阻塞 `S1`**；时机 `S14`，正文程度 `S14` 再定，**现在不知道怎么写，S14 根据 v1 实际开发 + 其他项目写**；0 字节）。
