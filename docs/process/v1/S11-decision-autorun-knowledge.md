# S11 契约正文（决策 + autorun + 知识库二期 + skills zip）

> 状态：契约（拆分为三个施工批次，见 §1）
> 代码入口：`src/aris/core/llm/decision.py`、`src/aris/autorun/`、`src/aris/knowledge/`、`src/aris/behavior/skills/`
> 事实查看：`aris services list`、`aris knowledge list`
> 上游契约：`v1.0.0-plan.md` §4.9 / §4.11 / §4.12 / §4.14 + `S12-webui.md`（页面部分）

## 1. 批次拆分

| 批次 | 范围（契约节） | 施工文档 | 计划 tag |
|---|---|---|---|
| S11.1 | skills zip 后端导入（§4.14） | `S11.1-skills-zip.md` | `alpha-v0.8.1` |
| S11.2 | 决策门控（§4.12）+ autorun（§4.11）+ 平台 `decision_batch` 接线 | `S11.2-decision-autorun.md` | `alpha-v0.8.2` |
| S11.3 | 知识库二期（§4.9） | `S11.3-knowledge-v2.md` | `alpha-v0.8.3` |

页面（WebChat、autorun 任务页、KB 页、技能上传页）统一放 S12。
系统 PostgreSQL **二进制**支持（机器优先）与「外部 PG 服务（实验性）」口径见 §3。

## 2. 契约正文

> 本批只交后端 / CLI；契约里的 WebUI 入口（autorun 任务页、KB 管理 / 上传 / 检索试验页、技能上传页）
> 由 `S12-webui.md` 交付。CLI 必须具备对等能力（CLI ≥ 前端）。

### §4.11 autorun（定时与主动任务）

> 2026-11-01 确认：autorun 要做（旧 D11「暂不做」作废）；旧 v1 方案只沿用 fallback 相关结论。
> 2026-11-01 定稿：单表 + cid、决策失败语义、允许 Aris 自建任务。

**形态**

- 宿主侧持久化任务表 + 调度器 + 到期投递会话，**不是常驻 cron daemon**。
  参考 AstrBot（APScheduler：`AsyncIOScheduler` / `CronTrigger` / `DateTrigger`）与
  DSH（漏跑只补最近一次、跨重启保留、普通消息投回原会话）。
- 调度器与 `serve` 同进程、复用主事件循环；任务表落 PG（owner `autorun`，走 `store/migrate.py`）。
- **单表 + `cid` 字段**，不按角色分表；`cid` 决定投递到哪个角色的会话，WebUI / CLI 按角色筛选。

**任务表（契约字段）**

| 列 | 说明 |
|---|---|
| `id` | 任务 id |
| `cid` | 归属角色 / 目标会话 |
| `name` | 显示名 |
| `kind` | v1 只 `agent`（prompt 注入会话，走完整 agent loop）；`basic`（注册 handler）**延后 v1.x**（不符合「赛博生命」定位，见 todolist） |
| `trigger_type` / `trigger_expr` | 见「触发」 |
| `timezone` | IANA 时区，任务级 |
| `payload` | jsonb：`{prompt}` |
| `gate` | `never` / `auto` / `always`，见「决策门控」 |
| `enabled` / `run_once` | `once` 执行完自动 `enabled=false` |
| `status` | `idle` / `running` / `failed` / `expired` |
| `last_run_at` / `next_run_at` / `last_error` | 运行状态 |
| `created_by` | `webui` / `cli` / `agent` |
| `created_at` / `updated_at` | 时间一律存 UTC（`timestamptz`），展示按任务时区 |

**触发**

- 三种：`once`（ISO8601 时间点）/ `interval`（秒）/ `cron`（五段表达式）；
  以前的 daily / weekly 一律用 cron 的「分 时 日 月 周」表达。
- **cron 星期对外按标准 crontab 语义（0/7 = 周日）**，内部换算成 APScheduler 的「周一 = 0」——
  不换算会整体错一天；表达式里的星期用**英文缩写名**（MON/TUE/…）表达，绕开数字语义坑。
- 时区默认取全局配置（`autorun.toml`），任务级可覆盖。

**漏跑补偿**

- 启动 / 解冻 / 时钟跳变后重算 `next_run_at`，若已过期：
  - 周期性任务：**只补最近一次**，更早的丢弃并记日志（含丢弃条数）；
  - 一次性任务：补跑（闹钟不能吞），跑完置 `expired`。
- 补跑窗口 `catch_up_window`（默认 1 小时，可配）：超出窗口不补跑，只重算下次触发并记日志。
- 进程在任务执行中退出：重启后把遗留 `running` 视为中断，写 `last_error`，再按上面的漏跑规则处理。

**投递与串行**

- 到期不直接调模型，先进**该 cid 的会话串行队列**；排队超过 `max_delay`（默认 10 分钟）
  则丢弃并记日志。
- 投递形式：到期经 `chat.submit` 投一条 `InboundMessage`——**独立字段** `source="autorun"`、
  `trigger="autorun"`、`platform="frontend"`，供审计与 UI 区分，**不伪装成用户消息**；
  v1 只唤醒会话，不发外部平台。

**决策门控**

- `agent` 任务（v1 唯一任务类型）默认 `gate=auto`：到期先问决策模型（boolean，
  输入 = 任务上下文 + 决策环形缓冲逐字消息 + 人设，见 §4.12）
  → 要说话 / 做事才唤醒大模型；不要则只记审计与日志，**不消耗大模型**。
- `gate` 三档：`never`（跳过决策）｜`auto`（有决策模型就用，默认）｜`always`（必须决策，没有就失败）。
- **失败语义（2026-11-01 定；`no_decision_action` 定稿随 S11.2）**：
  1. **配了但调用失败**：可重试错误（429 / 5xx / 超时 / 网络）按退避**重试 1 次**；
     不可重试错误（鉴权 / 配额）不重试；仍失败进入第 3 步。
  2. **压根没配决策模型**：直接进入第 3 步。
  3. 第 3 步 = **`no_decision_action`**（`autorun.toml` 全局扁平键）：
     `deliver`（**默认**，投给该 `cid` 会话队列由主 LLM 判断）/ `skip`（error 日志 +
     `last_error` + 本次不执行）；**`gate=always` 不吃这个配置**——必须决策、没有就严格失败，
     绝不静默降级成「总是说话 / 总是执行」。
- 决策判定为「不说话 / 不做事」是正常结果，不是失败。

**Aris 自建任务**

- 提供 agent 工具：`task_create` / `task_list` / `task_cancel`（`created_by=agent`）。
- 只能操作本 `cid` 下、由 agent 创建的任务；v1 只有 `agent` 任务（`basic` 延后 v1.x）。
- 每 `cid` 任务数上限（默认 50，可配），超限拒绝并回错误。

**任务页与 CLI**

- WebUI 侧栏「任务」：按角色筛选的列表（名称 / 类型 / 下次触发 / 上次结果 / 开关 / 创建者）
  + 立即执行 + 编辑 + 删除 + 最近错误。
- CLI：`aris autorun list|add|enable|disable|run|rm`（能力 ≥ 前端）。
- 任务执行失败：写 `last_error`、`status=failed`、记审计；**不自动重试**（避免失败任务反复刷屏与烧钱），
  下次仍按原计划触发。

**其他**

- 属于「影响数据的活动」：订阅 `system.freeze` 暂停调度、`system.thaw` 恢复并重算；
  冻结期间到期的按漏跑规则处理，与备份共用同一套冻结机制。
- 任务表随 `<data>/` 一起备份。

### §4.14 从 zip 导入 skills

**现状（2026-11-06 核对）**：只有**内置**技能，目录是包内 `behavior/skills/<name>/`
（`note` / `doc-coauthoring` / `frontend-design`）；**没有任何导入入口，也没有 `<data>/skills/`**
（`AGENTS.md` 里写的 `<data>/skills/` 目前是空的，`SKILLS_DIR` 指向包内）。本批把「内置」与「用户」
拆成两层。

**两个根**

| 根 | 内容 | 谁写 |
|---|---|---|
| 包内 `behavior/skills/` | 随包内置技能 | 只有我们 |
| `<data>/skills/` | 用户导入 / 自建技能 | 用户（CLI / WebUI） |

- 发现顺序：内置先、用户后。
- **同名不覆盖**：同名视为导入失败并报冲突；要更新先删再导。静默覆盖会让「我导入了一个技能」
  变成「我替换了一个内置技能」，而且内置技能是我们随包发的，用户无从判断被换掉了什么。
- 关掉单个技能：v1 **不做技能级开关**——不想用就不激活（内置技能的菜单项仍会出现在 system prompt，
  有一点 token 成本）；用户技能可以直接删目录。要不要加 `skills.toml` 的 `[disabled] skills`，
  与 `tools.toml` 对称处理。

**zip 结构（只认两种，其余拒绝）**

1. 根目录直接是技能：`SKILL.md` + 可选 `tools.py` / `references/`；
2. 单一顶层目录：`<name>/SKILL.md` + …

多技能包、两层以上嵌套、没有 `SKILL.md` 的包一律拒绝。v1 不做批量导入。

**校验（导入前全过，一条不过就整体失败）**

- `SKILL.md` 必须有 frontmatter，`name` / `description` 非空；`name` 必须与目录名一致
  （不一致就拒绝——菜单名与目录名漂移会让 `activate_skill` 找不到目录）。
- 扩展名白名单：`.md` / `.txt` / `.py` / `.json` / `.toml` / `.yaml` / `.yml` / `.csv`；
  **拒绝**可执行文件、共享库、符号链接、绝对路径、`..`、`.` 开头的隐藏文件。
- 体积上限（2026-11-08 定）：做成 `skills.toml` 的 `[import]` 配置项，按三个维度设限——
  `max_total_mb`（默认 **10**）、`max_entries`（默认 **500**）、`max_file_mb`（默认 **2**）。
  必须按**解压后**算，不能只看压缩包大小（zip bomb 就是在压缩比上做文章）。
- **`tools.py` 会被 exec**：导入一个技能 = 允许它在 Aris 进程里跑任意代码，v1 **没有沙箱**。
  WebUI 必须显式警示并要管理员；CLI 要交互确认或 `--yes`。这条不能写成「已隔离」。

**落盘（原子）**

- 解压到 `<data>/skills/.tmp-<随机>/` → 校验 → `os.replace` 到 `<data>/skills/<name>/`；
- 任一步失败：删临时目录，目标目录**要么全新、要么完全没动**；不做「先删旧的再装新的」。
- 生效时机（2026-11-08 定）：导入 / 删除后标 `prompt_dirty`，**下一轮请求前重建 system prompt**
  （人设 + 工具提示 + 技能菜单），只付一次 cache miss，不要求重启；想要干净上下文用 `/#new-s`
  （见 §4.24）。不做「导入当下立即重建」——可能打断正在流式的轮次。

**入口**

- CLI：`aris skills import <zip> [--yes]`；列表 / 删除沿用现有 `skills.list` / `skills.delete` 服务。
- WebUI：技能页上传，冲突与失败原因逐条显示（不吞异常）。

**不做**：多技能批量导入、在线商店、远程 URL 导入、版本升级（v1 只支持删了再导）。

### §4.9 知识库二期

**基准事实**

- **不默认初始化**：与记忆同一原则——首次启动不建表、不下载 embedding 模型；创建知识库 / 首次摄入时
  才初始化。无库状态 = `uninitialized`（不是关闭、不是错误）。理由：知识库**硬依赖 embedding**
  （本地模型要下载、外联要可用），启动即初始化会让只想跑起来看看的用户卡在下载/联网失败上。
- **embedding 本地 / 外联适配**：外联连接在 `core/connection/embedding/`（与 `core/llm` 并列，统一连接页）；
  providers.toml 新增 `openai_embeddings` / `ollama_embeddings` / `gemini_embeddings` 三 api_format，
  embedding 为独立 provider 条目；适配器 httpx 手写不用 SDK；协议字段以官方文档为准。详见 `S11.3-knowledge-v2.md` §3。
- **知识库-lite 列为以后待办，v1 不做**：去掉 embedding 后的检索质量待验证，没有方案不立项。
- 存储 / embedding 走全局选择：providers.toml 顶层 `embedding_model = "provider/model"` 单引用
  （本地模型经 origin=local 投影，无「本地 / 外联」开关；空 = 未初始化）。

**多库（「分组」= 多知识库，2026-11-01 定）**

- 新增 `knowledge_bases` 表（id / 名称 / 描述 / 创建时间 / doc_count / chunk_count /
  `meta jsonb NOT NULL DEFAULT '{}'`）；`knowledge_docs` / `knowledge_chunks` 加 `kb_id`（冗余存，单表可检索）。
  `meta` 是预留扩展位，v1 只建空对象、不读不写，将来要按库配置时不用改列。
- **无「默认知识库」概念**：库全显式创建；旧数据一次性迁移归入普通库（名「知识库」，无特殊地位、
  可删可改名）；新装用户无迁移。
- **检索范围**：工具参数 `kb` 可选，**不填 = 查全部库**；填库名 / id = 只查该库。
  工具描述里动态列出可用库名（库多时列前 N 个 + 总数）。
- 每库设置 v1 **全局一套**（embedding 模型、分块参数都走 `knowledge.toml`），不按库配；
  表里留 `meta jsonb`，将来要按库配再加列。
- WebUI：KB 管理页（新建 / 重命名 / 删除）+ 上传时选目标库 + 检索试验可选库（无默认库 / 当前库概念）。
- CLI：`aris knowledge kb list|new|rename|rm`、`add --kb <名称>`（CLI ≥ 前端）。

**PDF 摄入（解析器 pypdfium2 / PDFium）**

- 解析器 **pypdfium2**：底层是 Chromium PDFium（C++），文本质量与速度接近 PyMuPDF；
  BSD / Apache 许可、约 3.9 MB、零 Python 依赖、`py3-none-*` 平台 wheel 不绑 CPython ABI；
  Python 3.15 可直接用，进主进程依赖以保证 WebUI 上传 PDF 无需命令行。
  按页取文本直接支持页码保留；不做 OCR、不抽内嵌图片。
- **不做 OCR**：扫描件 / 纯图片 PDF 抽不到文字 → 文档标记 `no_text` 并在 UI 提示（不静默成功、不入库）；
- **不抽取内嵌图片**（v1 不做 media 表，图片理解留给多模态）；
- 分块：按页内段落聚合到 500–800 字符，chunk 保留**页码**，检索结果引用显示「文件 › 第 N 页」；
  md / html 沿用现有标题层级切法。
- 保留现有去重与幂等口径：文档级 content hash，同路径重复摄入 hash 未变跳过、变了软删重建。

**混合检索（2026-11-01 定）**

- 稀疏侧：**jieba 分词 + 自实现 BM25**（与 AstrBot 同路，可解释、参数可调）。
  - 新增 `knowledge_chunk_terms`（chunk_id, term, tf）与 `knowledge_terms`（term, df）两张表；
  - BM25 在 SQL 里算：`IDF = ln((N-df+0.5)/(df+0.5)+1)`、TF 饱和度用 `k1=1.5` / `b=0.75`；
  - 摄入时分词并写 terms（与向量化同一批事务）；删除 / 重建文档时同步清 terms。
- 稠密侧：现有 pgvector HNSW 余弦检索，top-k 候选（默认 50）。
- **融合 = 加权 RRF**（2026-11-01 定，不用 min-max 加权和）：
  `score = w_dense/(k+rank_dense) + w_sparse/(k+rank_sparse)`，默认 `k=60`、
  `w_dense=0.7` / `w_sparse=0.3`；最终取 top 5。
  结果里同时带原始 `dense_sim` 与 BM25 分数供调试与模型判断。
- **rerank 不做，留 v1.x**（2026-11-01 定）：成本是每个人都会关心的问题；`knowledge.toml`
  预留 `rerank.enabled=false` 与 provider 字段，v1 不实现。
- 结果格式沿用既有约定 `{"type": "knowledge_search_results", ...}`，新增 `kb` 与 `page` 字段。
- CLI 与 WebUI 都要有；agent 只给检索工具，摄入走 CLI/WebUI。

**上传与任务（2026-11-08 定）**

- 任务进度继续放内存（`webui/tasks._jobs`，`MAX_JOBS=20`），重启即丢；页面写清，**不做持久化**。
- 去重补一层 **content_hash 去重（KB 内）**：同库内不同文件名但正文 hash 相同 → 直接 `skipped`，
  不重复算 embedding；跨库允许同内容各自入库（chunk 行按库隔离，跨库不去重不增加成本）；
  同路径仍按 `source_path` + `content_hash` 幂等。

**摄入中断与失败（2026-11-22 定）**

- **每文档一个事务、embedding 在事务外**：`读 content_hash（未变直接 skipped）→ 解析 / 切块 → 算向量
  （不占连接）→ 短事务（复核 hash、软删旧版本、插新版本）`。掉线 / Ctrl-C 只回滚当前文档，
  旧版本完好；重跑按 hash 幂等。
- **不建状态列、不建任务表、不做断点续传**：同一路径「有活跃文档版本」就是成功，进度只存在于本次
  CLI 输出或 WebUI 任务里。这样躲开 RAGFlow 那种「进度字段与数据不一致」的竞态，代价只是中断后
  重算那一篇的 embedding。
- **错误两级**：
  - 文档级（`LoadError`：读不了 / 格式不支持 / 切不出块；同路径被别的进程抢先写入 → 唯一索引冲突）
    → 记 `failed` 继续下一个；
  - 其它（`StoreUnavailable`、embedding 不可用、维度不符、代码异常）→ **中止整批**，抛 `KnowledgeError`。
    已提交的文档保留，不做「逐文件撞墙」。
- **异常不折叠**：用户可见文案带阶段与可执行下一步（如「写入失败：数据库连接中断，检查 `aris db start`
  后重试」），日志保留原始异常；`LoadError` / `ChunkingError` 统一继承 `KnowledgeError`，CLI 只在一处捕获。
- **CLI 退出码**：任一文档 `failed` → 1；全部 added / updated / skipped → 0；Ctrl-C → 130（顶层统一
  捕获，当前文档回滚、已提交保留）。
- **WebUI 任务**：多文件上传只要进入执行就返回 `done` + 逐项状态（`failed` 的那几项就是失败清单）；
  只有前置失败（模块关、没有文件、schema 不可用）才让 job `failed`。**不做重试按钮**——重传同名文件
  即重试（同名覆盖 + hash 幂等）。
- **索引失败不连坐**：`ensure_index` 失败只 warning + CLI 提示，退出仍 0（数据可检索，只是走精确扫描）；
  `reindex` 失败退出 1。
- **重试归属**：embedding 请求级重试放最内层（provider 内），沿用 §4.27 ① 的错误三分类与退避口径，
  429 读 `Retry-After`；摄入层**不整篇重试**，也不叠第二层。

## 3. PostgreSQL 来源与获取口径（定案）

- **系统优先**：探针链 `ARIS_PG_BIN > 系统 pg_config > <data>/pg`，用系统 `postgres` / `pg_ctl`
  管理项目自己的 `<data>/pgdata`；`<data>/config/store.toml` 提供 `pg.source = "auto|project|system"`
  正式入口，`ARIS_PG_SOURCE` 保留作临时覆盖。
- **系统要求不满足时**：PG 主版本与清单钉不符、缺 pgvector 或版本不符、已有 `pgdata/PG_VERSION`
  与系统主版本不符、系统二进制跑不起来、或压根没有系统 PG，一律**不自动下载便携 PG、不切数据目录、
  不删 `pgdata`**；WebUI 明确提示「安装 / 升级系统 PostgreSQL 与 pgvector，或安装便携版」并给「安装便携版」
  按钮。按钮在后台调用 `bootstrap_env` 只写 `<data>/pg`，复用 `webui/tasks.py` 任务进度（单飞防重复、
  进度不假造、失败可重试）。
- **连接外部已运行的 PG 服务**：降格为**实验性**，保留 `ARIS_PG_DSN` 直连能力，
  不列正式施工、不规范化备份 / 冻结 / 停库语义。
- 与 S10.6 正交：来源选择管「怎么起 PG」，三档策略管「要不要起 PG」，判据不变。
- **v1.0.0 操作原则**：正常操作全程只有「启动 Aris」需要命令行——打包版 `arisl serve`（`arisl` 仅限
  打包版，源码树为 `uv run aris serve`）；其余配置、数据、平台登录与运维均在 WebUI 完成。
  `aris db` / `aris doctor` 等保留为诊断与救援命令，不写入正常路径。
