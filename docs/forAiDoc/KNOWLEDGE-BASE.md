# 知识库（Knowledge Base）

> 状态：契约
> 代码入口：`src/aris/knowledge/`、`src/aris/store/`
> 事实查看：`aris knowledge ...`、服务清单看 `aris services list`

- 首期（两表 / 分块 / 摄入 / 检索）已实现；二期（多库 / PDF / 混合检索 / 外联 embedding）施工见
  `docs/process/v1/S11.3-knowledge-v2.md`，契约以 `docs/process/v1.0.0-plan.md` §4.9 为准。

---

## 1. 背景与定位

2026-09-14 用户提出要为 Aris 做「知识库」。经确认，其定位是：

> **面向外部资料的独立 RAG 知识检索能力** —— 与 Aris 的**个人记忆分开**，
> 走 embedding + 向量检索，用于让 Aris 检索并引用用户投喂的资料。

这与两处既有记录相关但**都不等同**，商讨时需明确对齐：

| 既有记录 | 关系 |
|---|---|
| skills 系统（`SKILLS.md`，已实现） | 知识库**不做成独立 skill**（A3 已定：不做 skill，经大总线暴露；不加 `knowledge` skill 包）；检索工具 `knowledge_search` 是普通 agent 工具 |
| 开发路线第 4 项 **记忆系统**（`memory/`） | 知识库是**独立模块 `knowledge/`**，底层向量与数据库设施由新建 `store/` 共享（A1 已定案，见 4.1） |

**注意**：知识库的出现**不取消记忆系统主线**，两者先后次序与关系尚未商讨决定。

---

## 2. 可沿用的既有地基（已定案，不重新讨论）

以下来自 `docs/forAiDoc/EMBEDDING.md`，直接沿用：

- **本地 embedding**：`store.embed` 经总线转调 `inference` 的独立 worker（推荐 Granite R2；维度随模型，不定死 384）；不做冷侧云端分层，一个表一种维度
- **存储**：PostgreSQL + pgvector；**向量检索由数据库执行**，与 provider 无关
- **实现方式**：走 RAG，但**不用现有框架**（LangChain / LlamaIndex 等），自研轻量实现
- **表结构预留宽松**，为后续 GraphRAG 留口
- **重依赖隔离**：推理后端 / 运行时装进 `inference` 的独立 worker venv，主进程依赖保持轻量
- **模块间通讯走 `service/` 契约声明与 `.bind()`**，路径由模块路径 + 函数名自动派生
- 密钥一律放 `<data>/config/secrets.toml`；文档中禁止写死密钥

---

## 3. 数据库环境部署方案

- 便携 PostgreSQL 19.0 + pgvector 1.0.0（pgvector 走源码编译，版本钉变更后自动升级）；版本常量见 `src/aris/infra/components.py`，事实查看 `aris components list` / `aris db status`。
- PG 由 micromamba 获取并装进 `<data>/pg/`，数据与缓存收在 `<data>/` 下，不污染用户主目录；引导与升级逻辑见 `src/aris/store/bootstrap.py`。
- 分发方式（S13 前 pgvector 尚无 conda 二进制）见 `docs/process/v1.0.0-plan.md` §3.10.1 与 `docs/process/v1/S13-packaging.md` §4.1；发行包不得要求用户装编译器。
- 分层与迁移：owner 模块自己的 `migrations.py` 登记迁移，备份版本常量由守卫测试对照全部 owner；CLI 为 `aris db init|start|stop|status|migrate|psql`。

## 4. 已定案：A 边界与归属 / D 检索侧

### 4.1 A. 边界与归属

**A1 —— 新建两个顶层模块，共享基础设施：**

| 模块 | 职责 | 边界 |
|---|---|---|
| `store/` | embedding 抽象（文本 → 向量，Protocol + 多实现）+ PostgreSQL/pgvector 基础设施（DSN、连接池、迁移、向量检索 SQL helper） | **不认识** `knowledge/` / `memory/`，不做业务语义 |
| `knowledge/` | 知识库业务：摄入、分块、来源管理、检索语义 | 连接经总线 `store.connect` 取得（DSN/凭据归 store），业务 SQL 归自己 |

- `memory/` 后续实现时**复用 `store/`**，不自建第二套连接/迁移/embedding。
- **模型本体放 `<data>/models/`**，不进仓库（与「数据不进 git」一致）。
- 依赖方向：`knowledge →（总线）→ store`；底层永不反向依赖业务模块。

**A2 —— 存储实现细节归 `store/`**：热/冷两套 provider、维度差异（384/1024）、
多表并存等既有定案（见 `EMBEDDING.md`）全部落在 `store/` 内部，业务模块只感知
「向量维度」与「表名」这类契约。

**A3 —— 不做 skill。** 知识库属**内部底层设施**，能力经**大总线**暴露；
skill 是**外部扩展接口**，内部模块绕经 skill 只增一层壳与延迟。

**启用开关**：`<data>/config/modules.toml` 的 `[modules] knowledge`（v0.4.4 W3 起并入；
关闭后知识库不装配、服务不注册，依赖它的 WebUI 也会被级联跳过）。

**总线服务（实施时落表）**：
- `store.embed` —— 文本 → 向量（按 provider 参数化）
- `store.health` / `store.migrate` —— 连接健康与 schema 迁移
- `knowledge.search` / `knowledge.ingest` / `knowledge.sources`

> 跨模块通讯契约见 `docs/forAiDoc/MMCB.md` 与 `AGENTS.md` §6（旧总线契约已归档为 `CMCB-archive.md`）。

### 4.2 D. 检索侧

- **D1 —— agent 工具自主调用**：暴露 `knowledge_search` 工具，与 `web_search`
  并列，由 Aris 自己判断何时查；**不做每轮自动 RAG 注入**（阈值误判会污染上下文
  且难调试）。后手：若实测 Aris 不主动查，再评估「system prompt 里列知识库目录」
  这类低成本提示（类似 skills 菜单），**不改 `knowledge/` 模块**。
- **D2 —— 第一阶段纯向量检索**（pgvector ANN），零新依赖。混合检索（向量 +
  全文）与 rerank 均列第二阶段。**注意**：PG 无内置中文分词，混合检索要先解决
  分词（`zhparser`/`pg_jieba` 需编译进 PG，`pg_trgm` 为退路），此事第二阶段单独定。
- **D3 —— 结果格式沿用 `web_search` 约定**：外层 JSON
  `{"type": "knowledge_search_results", "results": [...]}` + 内部 markdown 省 token，
  每条带自增 id；**必须带来源标识**（文件路径 + 标题 + 位置/序号）——可引用是
  知识库的存在意义。
- **D4 —— 与记忆检索保持两条独立通路**，契约形态对齐，**不合并统一入口**：
  记忆 = 自身所知，知识 = 外部资料需引用，信任级别不同，合并会让 Aris 分不清
  来源、也让调试变难。将来若要合并，因契约一致属纯加法。

---

## 5. 已定案：B 摄入侧 / C 存储与切分

### 5.1 B. 摄入侧

- **B1 数据来源**：**本地文件/目录投喂**起步，顺带 **HTML / 网页存档**（`trafilatura`
  已是既有依赖，成本低）。**不做**：目录监听（`watchdog` 常驻 + 新依赖，牵入后台进程
  概念）、PDF（重依赖 + 表格/扫描件解析质量参差）、从对话自动沉淀（与「用户投喂外部
  资料」的定位不同，且易污染知识库）——均列后续。
- **B2 格式范围**：`md` / `txt` / `html`；PDF 列第二阶段。
- **B3 触发方式**：**CLI 先行**——`aris knowledge add|list|remove|search`。WebUI 上传
  排第二（后台骨架已有，落盘后调同一个 `knowledge.ingest` 服务，不重复实现）。
  **agent 不给摄入权限**：知识库定位是用户投喂，让 Aris 自己往里塞东西风险与收益
  不成正比；agent 只拿检索工具（见 4.2 D1）。
- **B4 增量与去重**：以**文档**为单位 + **content hash 幂等**：
  - 同路径重摄入：hash 未变 → 跳过；hash 变 → 旧块**软删**（`deleted_at`）后插新块
  - 两张表：`knowledge_docs`（路径 / 标题 / hash / mtime / 状态）与
    `knowledge_chunks`（块 + FK → doc）
  - **不做**向量级去重（成本高、收益低）

### 5.2 C. 存储与切分

- **C1 向量维度：本地 embedding 随模型，不定死 384；推荐 Granite R2**。理由（用户决策）：**不做冷侧云端分层**；且云端可能断联，走云端需额外写断联降级逻辑。代价与对策：
  - 本地推理属**重依赖**，装进 `inference` 的独立 worker venv，主进程不常驻；依赖缺失时给出可读提示
  - 本地 embedding 批量摄入是 CPU 密集型（`EMBEDDING.md` 实测连续压力约 1164% CPU）
    → 摄入**串行 / 限并发**，必要时降优先级，避免打满主机
  - 表结构**按维度参数化**（`store/` 提供建表 helper，维度取自 provider），日后换
    维度只需重建该表 + 重摄入，代码不动
- **C2 分块策略**：**标题层级切 + 定长兜底重叠**。md 按 `##`/`###` 切 section，超长再
  按段落切，overlap ≈15%；纯文本 / HTML 按段落聚合到 500–800 字符。块保留
  `heading_path`（如「安装 > 依赖」）并在检索结果中展示，提升可引用性。
  **不做**语义切分（需额外模型、收益不稳）。
- **C3 元数据字段**：`doc_id` / `source_path` / `source_hash` / `source_mtime` /
  `title` / `heading_path` / `chunk_index` / `char_count` / `content_hash` /
  `ingested_at` / `deleted_at`，另留 `meta jsonb` 兑将来（沿用「表结构预留宽松」）。
- **C4 索引与参数**：HNSW + `vector_cosine_ops`，`m=16` / `ef_construction=64`（先用
  pgvector 默认值跑通再调）；查询期 `ef_search` 可调（默认 40）；top-k 默认 5；
  **初期不设相似度阈值**（避免误杀）。**先导数据、后建索引**。

### 5.3 实现次序

**`store/` 底层先行**：PG 环境 bootstrap → 连接池 → 迁移 → embedding provider →
建表 helper，跑通后再做 `knowledge/` 的摄入与检索；`memory/` 随后复用同一底层。

### 5.4 实现状态

| 分层 | 文件 | 说明 |
|---|---|---|
| 表 | `knowledge/migrations.py` | `knowledge_docs`（文档级）+ `knowledge_chunks`（块级，本地 embedding 向量、维度随模型不定死 384、冗余 source_path/title 以便单表检索） |
| 载入 | `knowledge/loaders.py` | md / txt / html；html 用 BeautifulSoup 转 markdown（trafilatura 会抹平标题层级，实测弃用） |
| 分块 | `knowledge/chunking.py` | 标题层级切 + 定长兜底重叠；代码围栏内的 `#` 不算标题 |
| 业务 | `knowledge/service.py` | 摄入（hash 幂等 + 软删重建）/ 列举 / 移除 / 纯向量检索 / 建索引 |
| 入口 | `aris knowledge add\|list\|remove\|search\|reindex` | 开关 `<data>/config/modules.toml: [modules] knowledge` |

**实测（2026-09-18）**：
- `uv run pytest` **78 passed**，含端到端用例「摄入 → 幂等跳过 → 变更重建 →
  检索带来源 → 移除后查不到」（数据库未运行时自动跳过）
- CLI 冒烟：摄入 `docs/forAiDoc/KNOWLEDGE-BASE.md` → 23 块；检索
  「知识库的向量维度为什么选 384」命中 C1 段落（top-3 内），来源路径与标题路径
  一并返回；测试数据已移除

**已实现（续，2026-09-18）**：agent 工具 `knowledge_search`
（壳在 `knowledge/tools.py`，2026-10 起随 `.ai_tools` 声明契约自模块声明，
不再寄居 behavior 内置工具集）——D1 定案落地：
与 `web_search` 并列、**由 Aris 自主调用**，不依赖每轮自动注入。返回 D3 约定格式
`{"type": "knowledge_search_results", "query", "count", "results"}`，内部 markdown，
每条为 `id. 标题｜路径 › 标题层级（距离 x.xxx）` + 缩进内容。

> **为什么带距离**：C4 定案「初期不设相似度阈值」，纯向量检索对无关查询同样会返回
> 最近的若干片段（实测同名文档内 `0.229` 强相关 / `0.672` 弱相关），把距离交给
> Aris 判断比硬设阈值更稳妥；将来若加 rerank / 混合检索，再评估是否引入阈值。

**已实现（续二，2026-09-18）**：WebUI 知识库页 `/knowledge`（B3 二阶段）——
多文件上传（md / txt / html）→ 落盘 `<data>/knowledge/`（**同名覆盖**）→
后台任务摄入 + 页面轮询进度；文档列表 / 移除 / 检索试验 / 重建索引。
限额与目录见 `<data>/config/knowledge.toml`；安全上文件名只取 basename + 后缀白名单 +
落盘前再校验父目录（防穿越）。详见 `docs/forAiDoc/WEBUI.md`。

**待实现**：多库 / PDF / 混合检索 / 外联 embedding（二期，施工见 `docs/process/v1/S11.3-knowledge-v2.md`）。

### 5.5 摄入中断与失败

- **每文档一个事务，embedding 在事务外做**：读 hash → 解析 / 切块 → 算向量（不占连接）→ 短事务
  （复核 hash、软删旧版本、插新版本）。中断 / 掉线只回滚当前文档，旧版本保留，重跑按 hash 幂等。
- **不设状态列 / 进度字段 / 断点续传**：「同一路径存在活跃文档版本」即成功；进度只存在于本次输出
  或 WebUI 任务里，避免「进度与数据不一致」的竞态。
- **文档级错误继续、环境级错误中止**：解析失败、切不出块、同路径并发写入记 `failed` 后继续；
  连接失效、embedding 不可用、维度不符等中止整批，已提交的文档保留。
- **索引构建失败不连坐**：已写入的文档仍可检索（退化为精确扫描），只记 warning。
- 细节与退出码见 `docs/process/v1.0.0-plan.md` §4.9；连接失效语义见同文件 §3.7。

---

## 6. 商讨结论记录

> 每达成一项结论，在此登记（日期 + 结论 + 影响范围），并同步到
> `AGENTS.md` 对应章节与 `PROGRESS.md`。

| 日期 | 议题 | 结论 | 影响 |
|---|---|---|---|
| 2026-09-14 | 定位 | 面向外部资料的**独立 RAG 知识检索能力**，与个人记忆分开 | 需明确与 `memory/` 的边界（A1） |
| 2026-09-18 | 数据库部署（原前置阻塞） | **micromamba + conda-forge** 便携 PostgreSQL + pgvector，脚本探测缺失后自动获取，不依赖系统安装（见第 3 节） | 前置阻塞解除；代码只认 DSN，不影响 A/B/C/D |
| 2026-09-18 | A1/A2/A3 边界与归属 | 新建 **`store/`**（embedding + PG 基础设施）+ **`knowledge/`** 两模块，共享底层、依赖单向；**不做 skill**，经大总线暴露；开关 `<data>/config/knowledge.toml: enabled`（v0.4.4 起并入 modules.toml） | 目录结构与服务表定型；`memory/` 后续复用 `store/` |
| 2026-09-18 | D1/D2/D3/D4 检索侧 | agent 工具**自主调用**（无自动注入）；第一阶段**纯向量**；结果格式沿用 web_search 约定 + **必带来源**；与记忆**两条独立通路** | 对外契约定型；`knowledge_search` 工具与 `store.embed` 服务可直接实现 |
| 2026-09-18 | B1–B4 摄入侧 | 本地文件/目录 + HTML 起步（**无 PDF / 目录监听 / 对话沉淀**）；**CLI 先行**，**agent 不给摄入权**；content hash 幂等 + **软删重建** | 摄入链路定型；`knowledge_docs` / `knowledge_chunks` 两表 |
| 2026-09-18 | C1–C4 存储与切分 | 维度 **本地 embedding 随模型，不定死 384；推荐 Granite R2**（不占云端）；标题层级切 + 定长兜底重叠；元数据 11 字段 + `meta jsonb`；HNSW cosine `m=16` / `ef_construction=64`，先导数据后建索引 | 表结构定型；本地 embedding 列可选依赖 + 摄入限并发 |
| 2026-09-18 | 实现次序 | **`store/` 底层先行**，再做 `knowledge/`，`memory/` 随后复用 | 下一步进入实现 |
| 2026-11-22 | 摄入中断与失败 | 每文档一事务、embedding 在事务外；不建状态列 / 不续传；文档级错误继续、环境级中止；索引失败不连坐（见 5.5） | S5 / S11 按此实现 |
| 2027-01-02 | 外联 embedding 连接 | providers.toml 三 api_format（`openai_embeddings` / `ollama_embeddings` / `gemini_embeddings`）+ 独立 provider 条目 + 顶层 `embedding_model` 单引用（本地经 local 投影，无本地/外联开关）；适配器 httpx 手写不用 SDK；落 `core/connection/embedding/` | S11.3 按此实现 |
| 2027-01-02 | 多库语义 | **无默认库**（库全显式创建，旧数据迁入普通库）；去重范围 = KB 内（跨库允许同内容）；`add --kb` 恰好一库时可省略 | S11.3 按此实现 |
| 2027-01-02 | 检索降级 | 检索时 embedding 不可用 = 整体报错（不静默降级 BM25-only，与摄入环境级中止同口径） | `knowledge_search` 工具契约 |

（待续）
