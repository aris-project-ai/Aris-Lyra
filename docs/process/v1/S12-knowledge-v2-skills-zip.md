# S12 知识库二期 + skills zip

> 状态：未开工（契约正文已就位；施工任务待开工前重写）
> 代码入口：`src/aris/knowledge/`、`src/aris/behavior/skills/`
> 事实查看：`aris knowledge list`、`aris services list`

## 1. 一句话

知识库从「单库 + 向量」升级为「多库 + PDF + 混合检索」；技能支持从 zip 批量导入。

## 2. 契约正文（自 `v1.0.0-plan.md` 搬入，一字未改）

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
- **知识库-lite 列为以后待办，v1 不做**：去掉 embedding 后的检索质量待验证，没有方案不立项。
- 存储 / embedding 走全局选择（本地或外联）。

**多库（「分组」= 多知识库，2026-11-01 定）**

- 新增 `knowledge_bases` 表（id / 名称 / 描述 / 创建时间 / doc_count / chunk_count /
  `meta jsonb NOT NULL DEFAULT '{}'`）；`knowledge_docs` / `knowledge_chunks` 加 `kb_id`（冗余存，单表可检索）。
  `meta` 是预留扩展位，v1 只建空对象、不读不写，将来要按库配置时不用改列。
- 旧数据迁移：现有单库数据自动归入「默认知识库」，首次启动迁移一次；新装用户无迁移。
- **检索范围**：工具参数 `kb` 可选，**不填 = 查全部库**；填库名 / id = 只查该库。
  工具描述里动态列出可用库名（库多时列前 N 个 + 总数）。
- 每库设置 v1 **全局一套**（embedding 模型、分块参数都走 `knowledge.toml`），不按库配；
  表里留 `meta jsonb`，将来要按库配再加列。
- WebUI：KB 管理页（新建 / 重命名 / 删除 / 切换当前库）+ 上传时选目标库 + 检索试验可选库。
- CLI：`aris knowledge kb list|new|rename|rm`、`add --kb <名称>`（CLI ≥ 前端）。

**PDF 摄入（2026-11-01 定，解析器 PyMuPDF）**

- 解析器 **PyMuPDF（fitz）**：快、文本质量好；它是 **AGPL**，与我们的 AGPL-3.0-or-later 兼容
  （这也是选 AGPL 的顺手收益之一）。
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
- 去重补一层 **content_hash 全局去重**：不同文件名但正文 hash 相同 → 直接 `skipped`，不重复算 embedding；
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

