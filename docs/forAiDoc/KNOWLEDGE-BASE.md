# 知识库（Knowledge Base）

> 状态：**首期已实现（契约）**；二期（PDF / 混合检索 / 多库）**尚未开工**，
> 以 `docs/process/v1.0.0-plan.md` §4.9 为准，开工时按那节重写本文。
> 代码入口：`src/aris/knowledge/`；事实查看：`aris knowledge ...`。
> 本文前半部分（§3–§5）记录的是**首期定案**，实现已完成，可以照此理解现状。

- 起始日期：2026-09-14
- 开发分支：`feat/knowledge`（`store/` 部分已并入 `develop` @ `273a0cf`）
- 阶段：**首期已实现（2026-09-18）**——A/B/C/D 全部议题与部署方式均已定案，
  `store/` 三块地基 + `knowledge/` 首期（两表 / 分块 / 摄入 / 检索）已跑通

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

- **Embedding 双 provider**：热记忆本地 embedding（**当前 Bekko，将要被 Granite R2 取代；维度随模型，不定死 384**，
  OpenVINO CPU）/ 冷记忆云端 Cloudflare BGE-M3（1024 维），**维度不同不混表**，
  各建独立 pgvector 表
- **存储**：PostgreSQL + pgvector；**向量检索由数据库执行**，与 provider 无关
- **实现方式**：走 RAG，但**不用现有框架**（LangChain / LlamaIndex 等），自研轻量实现
- **表结构预留宽松**，为后续 GraphRAG 留口
- **重依赖隔离**：sentence-transformers / openvino 等放 `pyproject.toml` 的
  dependency-group `embedding`（默认安装、代码侧懒加载；轻量环境可
  `uv sync --no-default-groups`）
- **模块间通讯走 `core.call` / `core.provide`**，服务命名 `module.service`
- 密钥一律放 `.env`；文档中禁止写死密钥

---

## 3. 数据库环境部署方案（2026-09-18 定案）

**问题**（2026-09-14 实机探测）：`psql` / `pg_config` / `pgvector` / `postgresql`
服务均不存在，`docker` / `podman` 也没有。而"要求用户先 `pacman -S postgresql`"
与项目既有规范（clone 下来就能用）相冲突。

**定案目标**：**不依赖系统安装**，由项目脚本按需自动获取便携实例；系统已装则直接用。

### 3.1 探针链（按序命中即终止）

1. `ARIS_PG_BIN` 环境变量（显式覆盖，指向外部安装）
2. PATH 中的 `pg_config` / `postgres`（系统已装则直接用）
3. 项目内 `<data>/pg/bin/postgres`（脚本此前自动装的）
4. 全无 → 自动下载（见 3.2）

`ARIS_PG_SOURCE=auto|project|system` 可收窄来源（默认 `auto`）：`project` 跳过系统
`pg_config`，`system` 跳过 `<data>/pg`；`ARIS_PG_BIN` 始终最优先。系统 PostgreSQL 未必
装了 pgvector，此时 `CREATE EXTENSION vector` 会失败——用 `project` 强制走便携实例。

### 3.2 获取方式：micromamba + conda-forge（定案）

实测排除 **EDB 官方 binaries tarball**：`get.enterprisedb.com/postgresql/
postgresql-*-linux-x64-binaries.tar.gz` 现返回 **403**（改走 `getfile.jsp`
许可跳转），无法脚本化，且本身不含 pgvector。

定案改用 **conda-forge**：

- `postgresql` 与 `pgvector` **同源**，版本匹配由 solver 保证（conda-forge 上
  `pgvector` 有 linux-64 / linux-aarch64）
- **精确钉死**（不写 `>=`：浮动在 PG 大版本钳制下会静默落到旧版本，等于假约束）。
  目标版本是 `postgresql=18.6` + `pgvector=0.8.6`（2026-11-06 定），两者**绑死**——
  pgvector 0.8.6 要求 `libpq >=18.6`，PG 17 最高只能配 0.8.1。
  **S1 收编清单时先保持 `17` / `0.8.1`**（与现有 `<data>/pgdata` 一致），
  S5 连同 `<data>/pgdata` 重建一起切到 `18.6` / `0.8.6`。
  版本常量在 `infra/components.py`，升级 = 改那里 + 发版。
- 由 **micromamba 单文件静态二进制**驱动，**免 root、免编译**，安装到 `<data>/pg/`
  （`.gitignore` 已覆盖 `<data>/`，仓库零体积增长）；下载地址**按 CPU 架构选**
  （`micromamba-linux-64` / `micromamba-linux-aarch64`），sha256 按架构分开记
- 首次下载实测约 **40MB**（29 个包；原先估的 300MB 偏保守）——走单一路径，
  不保留"系统 pacman 优先"的双路径分支

**pgvector 直接取 conda-forge 预编译包，不源码编译。** 依据（已读源码确认）：
pgvector 在 glibc Linux + GCC/Clang 上会自动启用 `USE_TARGET_CLONES`
（`src/halfvec.h`），生成 `target_clones("default", "fma")`，**运行期按 CPU 选 FMA
快路径**，通用编译的包同样吃到 SIMD。而本机 CPU 为 Xeon E5-2673 v3（Haswell-EP），
**无 AVX-512**，`-march=native` 相比 `target_clones` 无额外收益。

> 可选后手（当前不需要）：若日后换到支持 AVX-512 的 CPU，可用该 PG 的 `pg_config`
> 源码编译 `make OPTFLAGS="-march=native"` 覆盖，收益量级约 10~20%。

### 3.3 实现形态与职责（幂等）

**实现落点在 `store/` 模块（Python），不另写 shell 脚本**——原先设想的
`scripts/pg-bootstrap.sh` / `pg-ctl.sh` **取消**：探测与生命周期统一在 Python 编排
（`subprocess` 调 `initdb` / `pg_ctl` / `psql`），避免 shell 与 Python 两套探测逻辑
日后各自漂移。

| 文件 | 职责 |
|---|---|
| `store/pgenv.py` | 探针链 + `PgEnv`（bin / pgdata / run / port / user / db）+ DSN 拼装 |
| `store/bootstrap.py` | micromamba 获取（sha256 校验）→ conda 环境 → `initdb` → 启停 → 建库 → 建扩展 → `versions.txt` |
| `store/db.py` | psycopg 连接与探活（对外总线服务 `store.health`） |
| `store/conf.py` + `<data>/config/store.toml` | embedding 可调参数（provider / 模型 / batch / 截断维度）；外部组件镜像 `[mirror]` |
| `store/embedding/` | embedding 抽象（Protocol）+ 本地 Bekko provider（懒加载；总线服务 `store.embed`） |
| `store/migrate.py` | 轻量迁移：按 `(owner, version)` 记录到 `store_schema_migrations`，每条单事务，防历史改写 |
| `store/vector.py` | pgvector 通用 helper：建 HNSW 索引 / upsert / 近邻检索 / 维度读取（标识符校验 + 算子白名单） |

- CLI：`aris db init|start|stop|status|psql`（`psql` 的后续参数原样透传）
- 服务端口默认 **55432**，避开将来系统 PG 的 5432；socket 落 `<data>/pg/run`，
  仅监听 `127.0.0.1`
- micromamba 的**版本 / 架构相关 URL / sha256 常量收在 `infra/components.py`**（2026-11-06 定），
  与 PG、embedding 同一份清单；升级 = 改该文件 + 发版。用户层 `store.toml` 的 `[mirror]`
  只能覆盖 `url`（`sha256` 永远取清单）
- Python 侧依赖 `psycopg[binary]`（自带 libpq，不依赖系统 libpq）
- **系统已装则不下载**（`ARIS_PG_BIN` / `pg_config` 命中）：只确保库与扩展存在；
  系统 PG 缺 pgvector 时用 `ARIS_PG_SOURCE=project` 改走便携实例（CI 即如此）

**实现状态（2026-09-18 跑通）**：

- **数据库**：`aris db init|start|stop|status|psql` 全部可用；2026-09-18 首次跑通时为
  PostgreSQL **17.11** + pgvector **0.8.1**；**18.6 + 0.8.6 定为目标，S5 切换**
  （`<data>/pg` 约 166MB，另有包缓存 `<data>/pg-pkgs` 约 91MB 可随时删）。
  **升级必须重建 `<data>/pgdata`**：PG 大版本变了，集群目录不兼容，`pg_upgrade` 不在支持范围内。
  micromamba 与 conda 的根前缀、包缓存、元数据缓存以及 `HOME` 全部收在 `<data>/` 下，
  不污染用户主目录；`pg_ctl` 启动失败时会附带服务日志末尾，便于定位。
- **embedding**：`aris store info|embed` 可用；实测本地 Bekko a25m（v1 推荐改 Granite R2；不锁死单一模型） **384 维**编码通过，
  模型缓存落 `<data>/models`（约 224MB）。
- **迁移与向量 helper（2026-09-18 续）**：`aris db migrate` 可用；临时表上实测
  「建 HNSW 索引 → upsert → 余弦近邻检索 → where 过滤 → 维度读取」全链路通过，
  集成用例在 PG 未运行时自动跳过。`store/` 对外共 10 个总线服务：
  `store.health` / `store.embed` / `store.embed_dimension` / `store.connect` /
  `store.migrate.run|pending` / `store.vector.search|upsert|ensure_index|dimension`。
- **重依赖打包（2026-09-18 定案）**：embedding 栈（sentence-transformers /
  `optimum[openvino]` / openvino / `transformers<5.1` / torch + torchvision）放
  **dependency-group `embedding` 并加入 `[tool.uv] default-groups`**：`uv sync` 一次装齐
  （要轻量环境用 `--no-default-groups`），同时避开「`uv run` 隐式把额外依赖卸掉」的坑。
  **torch 与 torchvision 必须同锁 PyTorch CPU 源**（`[tool.uv.sources]` + explicit index）：
  两者不同源会报 `operator torchvision::nms does not exist`，进而 `transformers` 导入
  失败（实测踩到）。

### 3.4 边界

- **代码只认 DSN**，不感知是系统实例还是便携实例 → 本决策**不影响议题 A/B/C/D**
- WebUI 的「psql 未安装」提示保留，但降级为**兜底**：正常路径是引导用户执行
  `aris db init`

---

## 4. 已定案：A 边界与归属 / D 检索侧（2026-09-18）

### 4.1 A. 边界与归属

**A1 —— 新建两个顶层模块，共享基础设施：**

| 模块 | 职责 | 边界 |
|---|---|---|
| `store/` | embedding 抽象（文本 → 向量，Protocol + 多实现）+ PostgreSQL/pgvector 基础设施（DSN、连接池、迁移、向量检索 SQL helper） | **不认识** `knowledge/` / `memory/`，不做业务语义 |
| `knowledge/` | 知识库业务：摄入、分块、来源管理、检索语义 | 连接经总线 `store.connect` 取得（DSN/凭据归 store），业务 SQL 归自己 |

- `memory/` 后续实现时**复用 `store/`**，不自建第二套连接/迁移/embedding。
- **模型本体（Bekko 等）放 `<data>/models/`**，不进仓库（与「数据不进 git」一致）。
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

> **总线改名（已收口，2026-09-19）**：定名「跨模块通讯总线」（CMCB），
> 文档与注释已统一改名（架构文档 `docs/forAiDoc/CMCB.md`）；服务名等代码
> 标识符保持不变，详见 `AGENTS.md` §6 与 `CMCB.md`。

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

## 5. 已定案：B 摄入侧 / C 存储与切分（2026-09-18）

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

- **C1 向量维度：本地 embedding 随模型，不定死 384；当前 Bekko 将要被 Granite R2 取代**。理由（用户决策）：**云端是给 `memory/` 冷侧
  用的，与知识库无关**；且 Cloudflare 可能断联，走云端需额外写断联降级逻辑。代价与对策：
  - 本地 Bekko 属**重依赖**（sentence-transformers / OpenVINO，常驻约 1.5 GiB），
    放 dependency-group `embedding` 并默认安装；`store/` 对其
    **懒加载**，依赖缺失时给出可读提示（见 3.3 实现状态）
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

### 5.3 实现次序（2026-09-18 定案）

**`store/` 底层先行**：PG 环境 bootstrap → 连接池 → 迁移 → embedding provider →
建表 helper，跑通后再做 `knowledge/` 的摄入与检索；`memory/` 随后复用同一底层。

### 5.4 实现状态（2026-09-18 首期完成）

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

**待实现**：PDF 与混合检索（第二阶段）。

### 5.5 摄入中断与失败（2026-11-22 定，v1.0 契约）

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
| 2026-09-18 | C1–C4 存储与切分 | 维度 **本地 embedding 随模型，不定死 384；当前 Bekko→Granite R2**（不占云端）；标题层级切 + 定长兜底重叠；元数据 11 字段 + `meta jsonb`；HNSW cosine `m=16` / `ef_construction=64`，先导数据后建索引 | 表结构定型；本地 embedding 列可选依赖 + 摄入限并发 |
| 2026-09-18 | 实现次序 | **`store/` 底层先行**，再做 `knowledge/`，`memory/` 随后复用 | 下一步进入实现 |
| 2026-11-22 | 摄入中断与失败 | 每文档一事务、embedding 在事务外；不建状态列 / 不续传；文档级错误继续、环境级中止；索引失败不连坐（见 5.5） | S5 / S12 按此实现 |

（待续）
