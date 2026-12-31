# S10 记忆 + 角色

> 状态：已完成（2026-12-08 开工，2026-12-24 T1–T21 全部完成；未发版）
> 代码入口：`src/aris/memory/`（当前仅壳）、`src/aris/character/`（已有载体）
> 事实查看：`aris services list`、`aris config show memory`、`aris memory --help`
> 上游契约：`docs/forAiDoc/MEMORY.md`（记忆系统唯一真相源）+ 本文件 §9
> 发版：整批一个 alpha tag `alpha-v0.8.0`，**不拆子功能发版**（记忆与角色是紧密整体）

## 1. 一句话

给 Aris 装上**自己的记忆**：full（PG + pgvector）与 lite（SQLite + FTS5）两个后端，
事件 / 摘要 / 两周记三层产物，事实层与人物卡，按 `cid` 分区；角色从「配置文件」升级为
「有历史的人」。

## 2. 开工拍板（2026-12-08，开发者逐条确认）

| # | 议题 | 结论 |
|---|---|---|
| 1 | 是否拆成 S10a/b/c | **不拆**。记忆与角色是紧密整体，拆开必然做出残缺版 |
| 2 | 逐库迁移执行器 | **memory 自带**，不进全局 `store_schema_migrations`（见 §3） |
| 3 | 旧 `character.toml` 迁移 | **不做**。v1.0.0 之前不保证可迁移性与兼容性 |
| 4 | `<data>/memory/` 要不要进清单 | **不动清单**。备份是黑名单口径（排除可重建项），记忆天然在包内 |
| 5 | §4.26 历史界面放哪批 | **S10 做**（不推后续批次） |
| 6 | memory-lite 是否本批做 | **做**（与 full 同批，表结构一起定） |
| 7 | 换 embedding 影子表重建（§12.1） | **做** |
| 8 | 删 `behavior/skills/note/` | **删源码，不碰用户 `<data>/skills/`** |
| 9 | memory 与 store 的依赖 | `depends_on=("store",)`——**整体依赖**，不按后端分情况（模块以后只会加依赖，不会减） |
| 10 | `uninitialized` 要不要存字段 | **不存**。`character.toml` 里 `library_id` 缺键即「没有记忆库」，不加状态字段 |
| 11 | 库管理界面放哪 | `/memory` 的 **More** 标签页（参考图里那一栏就是为它准备的） |
| 12 | 大会话重算同步还是异步 | **同步 + loading 态**（实测见 §7.2） |
| 13 | 事实层 / 维护是否分批做 | **一次做完**，不减范围（只在批次内排先后） |

### 2.1 我按授权自行定的口径

| 议题 | 结论 | 理由 |
|---|---|---|
| schema 限定而非 `search_path` | 表名一律写 `mem_<id12>.table` | 见 §7.1（这是坑，实测过） |
| 备份关闭时做记忆互转 | **拒绝执行**，提示先开备份 | 互转不可逆，不静默跳过备份 |
| 用户中断维护调用 | **按失败处理**：抽到一半作废、原文不动、下次重跑覆盖 | 已有失败语义够用，不另造规则 |

## 3. 上游交代（别的批次记在 S10 头上的账）

> 规矩：**别的文档里关于本批的内容，搬进来；搬不动的放指针**。接手的批次要能只看这一节就知道自己欠了什么。

| 来源 | 欠什么 | 处理 |
|---|---|---|
| `S6-message-content-model.md` §8.8 | **`chat.history.read` 随 S10 落地**：「消费方是记忆；chat 在 `register()` 里 provide；**S10 开工时必须接手，不得遗漏**」 | **T8b** 落地，见 §5 |
| `S6-message-content-model.md` §8.4 | `/#new` S6 只做识别 + 未就绪提示，**完整语义待 S10 接通**。语义 = **上下文到阈值时的同一套行为**（① 事件抽取 → ② compact 摘要，两次调用），`/#new` 只是**第二个入口**，不是另一套规则 | **T10** 落地 |
| `S6-message-content-model.md` §7 | 思考链两列 `reasoning_content` / `reasoning_blocks` **不得参与检索、摘要输入、上下文正文组装** | 记忆抽取与 compact 只读 `content`，测试钉死 |
| `S7-llm-connection.md` §工具面 | 记忆读工具 `read_only=True` / `concurrency_safe=True`；记忆写工具两者皆 `False`；写随本轮串行 | **T15** 逐条标注 |
| `S7-llm-connection.md` | 记忆维护（compact / 抽取 / 两周记）**在 chat 串行队列里、不加锁、不与工具并行** | T9/T10/T11 遵守 |
| `S1-foundation.md` §配置 | `memory.toml [retrieval]` 等数值键**标 `advanced`**，设置页开「高级记忆参数」才渲染 | **T1b** 三处登记 + 标记 |
| `S4-config-profile.md` §8 | 「角色与配置档的绑定关系」留给 S10 | **本批不做**：配置档是机器维度的，角色绑的是记忆库与模型，不绑 cfid（见 §7.4） |
| `S5.5-webui-unocss.md` | `/memory` 骨架页待 S10 接数据 | **T18** 落地 |
| `S8-settings.md` | 记忆项「无未保存改动才启用保存」的条件显隐 | T18 沿用既有机制，不新增 |
| `MEMORY.md` §9.1 / §10 | 存量回填经 `chat.history.read` 读原文；chat 缺失则 **记 warning 跳过** | T8b + T9 遵守 |
| `MEMORY.md` §5.3 | 实体消歧**必须读 `similarity_floor` 做偏移**，不能把 0.85 当普适常数 | T12 落地 |

## 4. 范围

### 4.1 本批做

- **memory 模块**：库元信息与物理隔离、full（PG+pgvector）与 lite（SQLite+FTS5）双后端、
  衰减（连续曲线）、检索五步（候选 → RRF → 重排 → MMR → 去重）、注入四块、事实层与人物卡、
  实体消歧、平台身份、事件抽取、compact、两周记、大会话时间轴、**换 embedding 影子表重建**、
  **互转（full ↔ lite）**、角色笔记。
- **角色系统**：`prompt.md` 单文件人设、cid 校验（目录穿越）、创建 / 改名 / 软删除 / 恢复、
  平台绑定、每角色模型绑定、默认角色首次播种。
- **接线**：`chat.history.read`（S6 欠账）、`/#new` 入口（与阈值触发同一套：事件抽取 + 摘要）、注入进请求副本、维护调用。
- **入口**：`aris memory …` / `aris character …` CLI、`/memory` 真实页（含 More 标签页）、
  `/history` 两视图（小会话 / 大会话）。
- **隔离**：多角色独立会话 + 独立串行队列 + 记忆互不串。

### 4.2 本批不做

- 头像（v1.x）、示例对话 few-shot（v1.x）、`aris memory` 的跨会话检索（v1.x）。
- 决策模型门控、autorun（S11）、WebChat 渲染（S12）。
- 语音 / 双工（v1.0 不做）。
- 插件接口（v1.1）：插件不能读写记忆库。
- 记忆强度预设（「轻 / 标准 / 深」）——**一律扁平键**，不造预设层。

## 5. 任务拆分

### 5.0 契约覆盖（`MEMORY.md` 20 节逐节对照）

> 目的：**改任务表时先看这张表**——任何一节失去承接方，就是漏项。这是「施工方案比契约短」的代价，用表兜住。

| `MEMORY.md` | 承接 |
|---|---|
| §0 定位 | 全批总纲（§1 一句话） |
| §1 两根轴 | T4 衰减 / T2 库绑定模型身份 |
| §2 四类产物 | T2 表结构 / T5 full 后端 |
| §3 事件 | T9 事件抽取 / T4 权重 |
| §4 权重与衰减 | **T4**（连续曲线，纯函数） |
| §5 事实层与人物 | T12 消歧与写入 / T8 人物块渲染 |
| §6 注入 | T8 注入四块 |
| §7 检索 | T7 检索五步 / T13 笔记 |
| §8 compact 与维护调用 | T10 阈值行为 |
| §9 写入与总结流水线 | T9 / T10 / T11 |
| §10 表结构 | T3 双套 DDL / T2 库隔离 |
| §11 测试与成本 | **T21** |
| §12 embedding 与模型 | T16b 影子表重建 |
| §13 memory-lite | T6 lite 后端 |
| §14 平台身份 | T12 identities |
| §15 WebUI 与 CLI | T17 CLI / T18 WebUI |
| §16 无决策模型时的降级 | **T12 实体消歧两条路径** + §8 DoD 表 |
| §17 与其它模块的边界 | §4.2 本批不做 |
| §18 `v1.x` | §4.2 本批不做 |
| §19 实现默认 | 全批 |

**为什么本文件比 `MEMORY.md` 短**：`plan-delivery.md` §12 规定每个任务只写「做什么 / 契约指针 / 验收命令」，
设计正文只在 `MEMORY.md` 一处——重写一遍就是两份真相源要同步，正是整顿掉的问题。
所以施工部分（§1–§8）只有 240 行，契约正文（§9）另有 457 行；本文件总计 700+ 行，已比同类 `Sx` 更长。


| ID | 任务 | 主要落点 | 判定 |
|---|---|---|---|
| T1 ✅ | **模块登记**：`ModuleSpec` + `ModulesConfig.memory` + `assemble()` + serve 步骤 + `<data>/memory/` + `REQUIRED_SERVICES` | `infra/modules.py`、`serve/` | A |
| T1b ✅ | **配置三处登记**：`PROFILE_FILES` + `seed/config/` + `config_registry.load_all()`；`memory.toml` / `compact.toml` 键全带 `advanced` 标记 | `infra/profile.py`、`config_registry.py`、seed | A |
| T2 ✅ | **库元信息**：`memory_library` 单行自描述、`mem_<id12>` / `libraries/<id>.sqlite` 推导、列库、`uninitialized` 探测 | `library/layout.py`、`meta.py`、`discovery.py` | A |
| T2b ✅ | **`store/vector.py` 支持 schema 限定**（§7.1 的必修项）：`qualified()` + 各函数加可选 `schema`，schema 与表名各自校验 | `store/vector.py` | A |
| T3 ✅ | **双套 DDL + 逐库迁移器**：`memory_migrations` 逐库记录，执行器对 full 切 schema、对 lite 连文件 | `migrations.py`、`library/upgrade.py` | A（真 PG） |
| T4 ✅ | **衰减纯函数**：`w_eff` 连续曲线、三档预设、晋升判定、tie-break、`similarity_floor` 偏移 | `decay.py` + `inference.embed.identity` 暴露地板 | A |
| T5 ✅ | **full 后端**：entries / entities / facts / event_entities / hits / identities / chunks 读写 | `backends/full.py` + `core/sql.py` + `memory/tokenize.py` | A（真 PG） |
| T6 ✅ | **lite 后端**：SQLite 方言 + FTS5 trigram + 短词回退 LIKE | `backends/lite.py` + `backends/dialect.py` | A |
| T7 ✅ | **检索五步** | `recall/retrieve.py` | A |
| T8 ✅ | **注入四块**（含人物块选卡与槽位投影渲染的读取侧）+ `library/registry.py`（按库打开后端）+ `memory.inject_context` + chat 接线（只进请求副本，拼在末条 user 消息开头）+ `inject.owner_label` 配置登记 | `recall/inject.py`、`library/registry.py`、`chat/session.py`、`conf.py` + seed | A+B |
| T8b ✅ | **`chat.history.read`**（S6 欠账）：分页读原文（keyset `(occurred_at, session_id, seq)`），只返回 `content` 与信封字段（思考链 / 工具永不出服务），默认只给 `user`/`assistant`，支持会话 / 时间 / kind 过滤；chat 在 `register()` provide | `chat/history.py` | A |
| T9 ✅ | **事件抽取**：`AgentLoop` 维护调用 + `maintenance` 标记；维护作用域（按 cid 的进程内 current：同一 cid 串行、不同 cid 可并行）；白名单闸门（`ToolContext.allowed_tools`：名单外拒绝且不执行、名单内越过 `tools.toml`、维护调用里白名单工具声明进 tools 数组而主对话工具面不变）；提示词（卸载 / 装载通知 + `MEMORY.md` §9.5 schema）；`extract_key` 幂等（先清同 key 抽取产物再写，一个事务）；60 条上限；维护工具 `memory_find_person` / `memory_write_events`（`enabled=False` 不进主对话） | `maintain/{extract,run,tools}.py`、`facts/predicates.py`、`core/tools.py`、`behavior/registry.py` | A+C |
| T10 ✅ | **阈值行为（compact）**：两档阈值判定（`effective_threshold` + 新键 `output_reserve`）；上下文大小三手（usage 采集含 `stream_options.include_usage` / 字符估算 / 超长 `ContextOverflowError` + 85/70/50/35% 回退）；① 事件抽取 → ② 摘要滚动合并；尾部保留；只写 `chat_messages` 的 compact 行（记忆库不存总结）；`/#new` 接通；重组顺序。**编排归 chat**（记忆关也能当普通对话 AI 用），记忆只消费结果 | `chat/{compact,compact_conf,history,session}.py`、`core/llm/{adapters,transport,formatters,errors,engine}.py`、`memory/service.py` | A+C |
| T11 ✅ | **两周记**：轮末事件入口 `chat.turn_finished`（chat 发事件、memory 订阅，chat 不知道记忆存在）；1 小时节流 + 失败冷却 + 密集跳过 + 不满 14 日历天早退 + 活跃天 ≥14 + 原料判定 + 锚点查表；独立维护上下文（不建 `chat_sessions` 行）；专用工具集 `memory_browse` / `memory_open` / `memory_search` + 唯一写工具 `memory_write_fortnightly_journal`；必须调用、多次=完全覆盖、空=失败、没写只 warning；一个事务落 `memory_entries(kind=fortnightly_journal)`，`source_ref` 记窗口与事件 id | `maintain/{fortnightly,run,tools}.py`、`memory/__init__.py`、`chat/session.py` | A+C |
| T12 ✅ | **事实层与人物卡写入侧**：归一化 → 同 cid 同 type 的 blocking（精确/别名 + 向量）→ 判定（**有决策模型用布尔 0.7，没有就「地板 + 偏移」**）→ 合并（身份/事实/事件关联改绑、`is_owner` 保留、印象多来源保留并标来源）；平台身份解析**不按 last_seen 兜底**；事实写入（再次确认只加 `confirm_count`、单值覆盖、双时态不伪造 `valid_to`）与更正（新行 + 旧行 superseded）；重要度与印象编辑；四个主对话工具（`enabled=True`）。人物块的选卡与槽位投影渲染在 T8 | `facts/{entities,identities,writer,predicates}.py`、`tools.py`、`backends/`、`maintain/extract.py` | A |
| T13 ✅ | **角色笔记**：每角色 `<data>/characters/<cid>/notes.sqlite`（`PRAGMA user_version` 记结构版本，不进记忆库、不依赖 PG）；一条 = 纯文本第一行即标题；`LIKE` 子串检索（通配符转义）+ 空 query 列最近；`[notes]` 上限拒绝不截断；cid 进路径前校验防穿越；4 个常驻工具（read / search 可选 `include_time`）；删 `behavior/skills/note/` | `notes.py`、`tools.py` | A |
| T14 ✅ | **大会话聚类**：1D 最大间隔切分（`d² = m(n-m)/n·(x̄₂−x̄₁)²` 最大处，递归到段内最大间隔 < 2 小时；前缀和 O(n)）；数据点 = user/assistant 的 `occurred_at`；物化 `memory_conversations` + 代际标记 `covers_upto_id`（无新消息不重算）；同步重算；服务 `memory.timeline.conversations` / `recompute`；`chat.history.read` 加 `include_content`、新增 `chat.history.latest` | `timeline.py`、`chat/history.py` | A |
| T15 ✅ | **工具面收编**：主对话面 `memory_search` / `memory_recall` / `memory_browse` / `memory_open` / `memory_chunks` / `memory_mark_important` / `memory_find_person` / 印象 / 重要度 / 事实更正 / 笔记（读 `read_only+concurrency_safe`、写两者皆否）；`scope.py` 让维护会话与主对话共用同一批函数；真实命中写 `memory_hits` + 续命 + 30 天 ≥5 天晋升；§6.2 兜底主动检索（`fallback_hours`、拼末条 user 末尾、`[记忆·按需检索]`、只注入不写库）；「上次记忆检索时刻」进程内状态；随机回忆（轮末窗口、随机间隔、10 分钟 ≤5 条、1~2 条加权随机、待注入只取一次）；昵称变更 System Tip；系统提示引导句 | `tools.py`、`scope.py`、`recall/{state,spontaneous}.py`、`facts/identities.py`、`chat/session.py`、locales | A |
| T16 ✅ | **角色系统**：两文件布局（`prompt.md` 默认空 + `character.toml`）；cid 校验（正则 / `.` `..` / 大小写不敏感查重 / 12 位十六进制自动生成）；创建 / 改名 / 改人设 / 软删除 / 恢复 / 彻底删除（`.trash`）；默认角色持久播种标记、删光不复活；平台绑定 A 方案（`platforms.accounts` 现算，`character.platform_ids` 不存镜像）；每角色模型（`character.model/set_model`，ChatSession 采用、`/#model` 持久）；两周记模型解析链；`registry.library_id_for(cid)` 补上 cid→记忆库读取 | `character/`、`platforms/__init__.py`、`chat/session.py`、`memory/{library/registry,service,maintain/fortnightly,conf}.py` | A+B |
| T16b ✅ | **换 embedding 影子表重建 + 互转** | `library/`、CLI | A+B |
| T17 ✅ | **CLI**：`aris memory …`（条目 / 检索 / 回忆 / 打开 / 时间轴 / 权重 / 标重要 / 钉住 / 可见性 / 硬删除 / 迁移 / 人物 / 事实 / 印象 / 归属 / 重要度 / 固定位 / 笔记 / 快照 / 重建 / 互转）与 `aris character …`（new / list / show / rename / set-prompt / model / library / delete / trash / restore / purge）；危险操作双确认；能力 ≥ 前端 | `cli/commands/{memory,character}.py`、`cli/parser.py`、locales | B |
| T18 ✅ | **WebUI**：`/memory`（事件 / 人物 / 统计 / 笔记 / More：筛选、详情、权重 / 标重要 / 钉住 / 可见性 / 硬删除、批量；人物卡编辑与事实更正；库迁移 / 重建 / 互转 / 快照 / 恢复 / 旧库清理）+ `/history`（小会话 / 大会话两视图，只读）+ `/characters`（独立页：创建含人设导入、改名、人设、模型 / 记忆库绑定、回收站）；读写经总线 `memory.*` / `chat.*` / `character.*`，lite 库不依赖 PG；`memory/admin.py` 是 CLI 与 WebUI 共用的管理面 | `webui/routes/{memory,history,characters}.py`、`webui/templates/`、`memory/admin.py`、`chat/history.py`、`cli/commands/memory.py` | B |
| T19 ✅ | **多角色隔离**：维护运行与两周记节流 / 冷却按 cid 分键，维护工具按 `ToolContext.cid` 取自己的运行；chat 每 cid 一条管线（不同 cid 并行、同 cid 串行）与每 cid 会话实例；测试覆盖会话 / 记忆 / 笔记 / 队列互不串 | `memory/maintain/{run,tools,fortnightly}.py`、`memory/{scope,tools}.py`、`chat/`、`character/` | A+B |
| T20 ✅ | **验收与契约同步**：DoD 九条 + AGENTS 核验；真机覆盖建库 / 互转 / 快照 / 笔记 / 多角色会话 / 注入 / 检索 / 决策 / compact / 两周记 / WebUI 读写，live 套件 9 passed。验收中发现并修掉：新建记忆库入口、`character purge` 解析、注入不解析 cid、检索无查询向量、refined 关键词漏事件、语义块无写入者、决策超时、未初始化仍暴露记忆工具、抽取无重问、维护工具未声明、lite 跨线程、混合列库时间类型 | 代码 + 本文件 + `PROGRESS.md` | A+B |
| T21 ✅ | **回归样例与测试成本口径**（`MEMORY.md` §11）：`pg` / `embedding` / `memory_regression` marker + `--strict-markers`；依赖判定收口到 `tests/support`；CI 普通档显式排除三类、集成档设 `ARIS_REQUIRE_PG` / `ARIS_REQUIRE_EMBEDDING` 防静默 skip；抽取回归样例在 `tests/regression/memory_extract/`，默认不收集、手动跑 | 测试与 CI | A+B |

**依赖顺序**：T1 → T1b → T2 → T3 → T4（纯函数先钉死曲线）→ T5/T6 → T7 → T8/T8b → T9 → T10 → T11
→ T12 → T13 → T14 → T15 → T16 → T16b → T17 → T18 → T19 → T20 → T21。

**T7 前置补账**：refined entries 的关键词 / 向量候选、HNSW 与 lite entries FTS 是检索五步的前置；T7 先补逐库迁移与后端只读检索方法，检索语义以 `MEMORY.md` §7 为准。

**T8 前置补账**：`library/registry.py`（按库打开后端）与 `inject.owner_label` 配置登记是注入服务的开工前置，先在 T8 补齐；cid→library 绑定读取随角色系统在 T16 补全前，注入按 library_id 取库、取不到即降级。人物块的选卡与槽位投影渲染（读取侧）归 T8 一次做完，事实写入与消歧归 T12，前后不回改同一文件。关键块内钉住条目排在靠 `w_eff` 进来的条目前面（钉住段内按 `pinned_at` 排序），每条带绝对时间前缀 `[YYYY-MM-DD HH:MM]`（`occurred_from` 换算，时区三列齐全时按条目自身时区、缺失时按本地时区）；关键/近期块显示文本用 `brief`（空时回退 `content`），超长硬截断到上限并加 `…`。

## 6. 目录结构

```text
src/aris/memory/
  __init__.py          register()：服务注册 + 迁移登记
  conf.py              MemoryConfig（memory.toml 全扁平键，带 advanced）
  service.py           总线服务实现体
  admin.py             管理面（CLI / WebUI 共用：条目 / 人物 / 事实 / 笔记 / 库运维）
  chunks.py            原文语义块切分与写入
  tools.py             memory.ai_tools 声明（ToolSpec 清单）
  decay.py             w_eff / 三档预设 / 晋升 / tie-break —— 纯函数，零 I/O
  migrations.py        双套 DDL 登记（full PG / lite SQLite）

  library/             ① 「库」这个概念
    meta.py            memory_library 自描述 + 初始化探测
    layout.py          物理位置推导 / 列库 / 复制库
    upgrade.py         逐库迁移执行器
    registry.py        库 → 后端实例（打开 / 热重载 / 关闭）
    create.py          新建库（lite 建文件 / full 建 schema）

  backends/            ② 两个后端，同一套接口
    base.py            MemoryBackend 协议
    full.py            PG + pgvector
    lite.py            SQLite + FTS5 trigram

  recall/              ③ 读路径
    retrieve.py        候选 → RRF → 重排 → MMR → 去重
    inject.py          常驻四块（含人物块选卡与槽位投影渲染）+ [记忆·…] 标记 + 降级

  facts/               ④ 事实层（写入侧）
    entities.py        归一化 / blocking / 判定 / 合并
    identities.py      平台身份 → 实体

  maintain/            ⑤ 写路径（全在 chat 串行队列）
    extract.py         事件抽取
    compact.py         阈值 + 摘要 + 滚动合并 + 双写
    fortnightly.py     两周记

  notes.py             角色笔记（独立 SQLite，不进记忆库）
  timeline.py          大会话聚类

src/aris/character/    carrier.py（改）/ prompt.py（缩）/ migrations.py（可选）
src/aris/chat/         session.py（接线）/ history.py（+ chat.history.read）
src/aris/cli/commands/ memory.py（新）/ character.py（新）
src/aris/seed/config/  memory.toml（新）/ compact.toml（新）
src/aris/webui/        routes/{memory,history,characters}.py、templates/*
```

## 7. 坑与守门

### 7.1 schema 限定 vs `search_path`（**必修，实测过**）

**问题**：记忆库是「一个 PG schema 一个库」，表名要写 `mem_<id12>.memory_entries`。
而 `store/vector.py` 的 `quote_ident` 只认裸标识符，**带点号直接抛错**：

```text
memory_entries            -> "memory_entries"     ✅
mem_abc123.memory_entries -> VectorError          ❌
```

**两条路，选第一条**：

| 方案 | 实测开销 | 结论 |
|---|---|---|
| **(a) schema 限定**：`quote_ident` 加可选 `schema` 参数，分开校验再拼 | 1.448 ms/次 | **采用** |
| (b) 借连接后 `SET search_path`，表名用裸名 | 1.349 ms/次 | 不用 |

差值 **99.6 µs/次**（7%），相对一次对话几十秒可以忽略。选 (a) 不是因为性能，是因为：

- **连接池不重置 `search_path`**：`psycopg_pool` 的 `_reset` 是可选回调，我们建池时（`store/pool.py`）
  **根本没传**。`SET search_path` 设完会留在连接上，下一个人借到就继承——**A 角色的查询读到 B 角色的记忆**，
  这种 bug 极难查。
- **PostgreSQL 官方文档明确警告**：把 schema 加进 `search_path` 等于信任所有对该 schema 有 CREATE
  权限的人，恶意用户可抢先建同名表或函数劫持查询。记忆按角色分区，正是这个风险场景。

**实现要求**：`quote_ident` 的表名部分仍走白名单校验，schema 名单独校验，**两边都不许拼接未校验的字符串**。

### 7.2 大会话重算是同步的（实测支撑）

最坏情况基准（每段 3 条消息、段间隔 5 小时，段数 ≈ n/3）：

| 消息数 | 段数 | 耗时 |
|---|---|---|
| 10,000 | 3,334 | 15 ms |
| 30,000 | 10,000 | 53 ms |
| 60,000 | 20,000 | 109 ms |

10 万条以内都是毫秒级，**同步重算 + loading 态**即可，不引异步状态机。

### 7.3 其余守门

- **思考链不得进记忆**：抽取与 compact 只读 `content`（S6 明确债务）。
- **注入不进历史**：常驻四块与兜底检索结果只拼在请求副本上，`history` 永远只有真实问答。
- **检索不改 `weight`**：只有真实命中写 `memory_hits`，晋升也在这条路径里。
- **迁移不可改写**：`(version, name)` 全库一致，改名即报错。
- **lite 也要有图与事实层**：三张表都建都维护，只砍递归 CTE。
- **不加锁**：每 cid 一条串行队列（多角色可并行，同一角色内严格串行）；两周记与随机回忆共用轮末窗口，两周记优先。
- **降级必须记日志**：取数失败跳过注入继续聊，绝不阻断对话。
- **不要提前做 S11 / S12**：决策门控、autorun（S11）、WebChat 渲染（S12）不在本批。
- **SQLite 与 psycopg 的接口差异必须逐项处理，不能共用一套写法**（2026-12-08 踩过三次）：
  DDL 类型（SQLite 不认 `uuid` / `timestamptz` / `now()`，时间一律 ISO8601 TEXT 由应用层写）、
  游标（`with conn.cursor()` 在 sqlite3 上抛 `TypeError`）、事务（sqlite3 连接没有 `transaction()`）。
  **每写一处 DDL / 查询都要问一句「两边都成立吗」**。
- **搬文档要校验代码围栏配对**（2026-12-08 踩过）：按章节切分时，``` 块可能被拆到两处，
  「非空行零丢失」的比对**发现不了**——它只查行在不在，不查围栏是否闭合。切完必须跑一遍围栏计数
  （偶数）并确认没有 `###` 标题落进代码块里。

### 7.4 角色不绑配置档（澄清 S4 遗留）

`S4-config-profile.md` §8 写了「S10：角色与配置档的绑定关系」。**本批不实现**：
配置档是**机器维度**的（这台机器怎么对外、连了谁），角色绑的是**记忆库与模型**。
一个角色换配置档没有语义——真要换，是整台机器换档。该条建议在文档同步时改成指针。

### 7.4.1 `pg_trgm` 对中文完全无效（2026-12-09 实测，已换方案）

契约原文写「关键词匹配（`pg_trgm` 或 tsvector）」。**实测证明前者不能用于中文**：

```sql
SELECT show_trgm('季度预算');   -- 返回空数组 {}（trigram 只对字母数字生成）
SELECT similarity('季度预算', '我们今天讨论了这个季度的预算安排');  -- 恒为 0
```

**改用**：

- **full**：应用层 **jieba 分词** → 存 `memory_chunks.content_tsv tsvector` → GIN 索引 →
  查询时同样切词拼 `to_tsquery`（词间 AND），PG 用 `simple` 配置（分词已在应用层做完）。
- **lite**：仍是 FTS5 + trigram（低配设备不该多背一个词典依赖），
  **只能命中连续 3 字子串**——有意接受的降级。

**为什么不用 PG 侧分词扩展**（zhparser / pg_jieba / pg_bigm）：要用户机器装 PG 扩展，
违反「运行时不改代码」（`AGENTS.md` §1）。

**顺带**：`core/sql.py` 承接了标识符校验（原在 `store/vector.py`）。
它是零依赖纯函数，放 `store` 会让业务模块为拼一个表名而跨模块 import（被 import 守门挡住）。

### 7.5 记忆系统的设计约定（2026-12-08 定，已落地）

> 这些是施工中定下的**实现级约定**，契约（`MEMORY.md`）没写到那么细。
> 长期规则在 `AGENTS.md`，v1 过渡约定在 `v1.0.0-plan.md` §3.10；这里只记记忆模块自己的。

**① 维度绝不硬编码**

- 已删 `inference.embed.FALLBACK_DIMENSION`：**拿不到维度就报错**，不猜。
- 维度从 `inference.embed.dimension` 来，最终来自模型 artifact 的 `embedding.json`。
- `MigrationContext.embedding_dim` 是参数，`vector(N)` 的 N 由它决定。
- 守门测试（`test_memory_dimension.py`）：384 / 768 / 1024 / 1536 四种维度各自建表宽度正确、
  两库不同维度并存、长度不符必须被数据库拒绝、lite 无向量列、记忆模块禁止维度常量。
  **这类检查靠行为，不靠静态扫描**——确有合法的模型适配写法会写具体数字。

**② 时区三列（`timestamptz` 只存 UTC）**

PG 的 `timestamptz` **不存时区**，只在插入时转成 UTC。想在回算时还原「对方当时的本地时间」，
必须另存：`occurred_from`（UTC）+ `occurred_from_tz`（IANA 名）+ `occurred_from_off`（当时偏移秒），
`occurred_to` 同上。**存 IANA 名而不只存偏移**：偏移随夏令时变，只存偏移永远不知道那是哪座城市。
lite 用 ISO8601 TEXT（自带偏移），只额外存 `_tz`。

**③ 发言人只认结构化字段**

- 身份来自消息信封：`chat_messages.speaker` + `sender_label`，经 `memory_identities` 解析。
- **绝不解码段头文字**（`[Matrix 群 | 小明]`）——那些在 `content` 里，可以伪造，只能展示。
- `memory_identities` 主键是 `(cid, platform, user_id)`，**昵称不是标识**：
  有人把昵称改成别人的名字，不能因此合并成同一个人。

**④ 解析不到发言人不兜底**

契约原文写「解析不到就按 `last_seen` 兜底」——**这条不实现**：
那会**把 A 的话记到 B 头上**，比忘记更糟。正确做法是新建一个只带平台身份的实体
（`name` 用 `sender_label`，无昵称时用 `用户_<id 后 6 位>`），下次自然能解析到。

**⑤ 合并实体的展示形态**

合并后同一个实体会有多段来源文本，必须能分清出处。渲染时：

- **单平台实体**：照常显示，不加说明（不制造噪音）；
- **多平台实体**：每段前加一行 `—— 来自 <平台>（昵称「X」，<起始日期> 起）`；
- 事实冲突时**两段都保留**并标来源，不自动合并、不覆盖；
- 印象（自由段）合并后仍须 ≤150 字，**由用户或模型重写，不机械拼接**；
- `is_owner` 合并时**保留**（同 `cid` 至多一个，不会冲突）。

数据来源：`memory_identities` 已有 `platform` / `nickname` / `nickname_history` / `first_seen`，
**不新增字段**。

**⑥ 人物卡是视图，不存表**

- `memory_entities` 只存**身份** + `importance` / `impression` / `is_owner` / `pinned_at` 这些字段；
- **「有没有卡」由查询现算**（有事实 或 有直接对话），不存 `has_card`；
- **槽位段是 `memory_facts` 的投影**，不存副本；
- 好处：删掉最后一条事实后卡自然消失，不会漂移；合并实体时也不会出现「合并了一半」的脏状态。

**⑦ `attrs` 字段已删除**

原 `memory_entities.attrs`（jsonb）全仓**零使用、无任何文档定义**，是死字段。
2026-12-08 删除。用户想写的结构化备注：短文本用 `impression`（自由段），
需要长期结构化的走 `memory_facts`（那才是「记一条 claim」的正道）。

**⑧ 切块参数可配**

`memory_chunks` 的切块信号（默认「30 条」或「约 4k token」）进 `memory.toml` 并标 `advanced`——
它们影响检索粒度，不同使用习惯下最优值不同。**回退到最近安全边界的规则不变**
（最小单位 = 消息、不切半条；话轮不拆；超长单条单独成块）。

**⑨ 谓词校验宽容**

`memory_facts.predicate` 写成 `StrEnum`（5 个单值 + 5 个多值，见契约 §5.2）。
模型返回未定义谓词时：**丢弃该条事实 + 记 warning**，不整轮失败（宽容降级，但不静默）。

**⑩ HNSW 索引建表时建**

`memory_entries` / `memory_chunks` 的 HNSW 在建表时就建（`IF NOT EXISTS`）。
空表建索引没有坏处；等数据攒够再建会长时间锁表。

**⑪ lite 也用部分唯一索引**

`memory_entities (cid) WHERE is_owner` 前端两套方言**同写法**——已实测 SQLite 3.53.1 支持
partial index。「主人至多一个」由数据库保证，不靠应用层检查。

### 7.6 审计遗留（2026-12-20 对 T1–T8 的逐条对照）

- **后端名字归一化口径统一**：full 的 `find_entities_by_name` 只做小写，lite 还去首尾标点与空白；
  契约 §5.3 第一步要求「去首尾标点 / 空白 + ASCII 小写」。真正的消歧层在 T12（`facts/entities.py`），
  统一口径随 T12 落地，不在两个后端各写一份。
- **`memory_entries.kind` 的 CHECK 未含预留的 `summary`**：契约 §10 说 summary 预留给大会话总结，
  v1.0 不产出；将来做大会话总结时按「迁移不可改写」新增一条迁移放宽 CHECK。

## 8. 验证（DoD）

| # | 验收 | 判定 |
|---|---|---|
| 1 | 两角色互不串（会话 / 记忆 / 笔记 / 队列） | A+B |
| 2 | 衰减是**连续曲线**，无数值台阶，`w_eff` 惰性计算不落库 | A |
| 3 | 检索不改 `weight`；只有真实命中写 `memory_hits`；兜底/随机回忆不算 | A |
| 4 | 注入只进请求副本，`history` 永远只有真实问答 | A |
| 5 | 互转（full ↔ lite）不丢内容，阻塞式、先备份、备份关则拒绝 | A+B |
| 6 | 两周记不建会话、失败只 warning、写工具只在该会话可见 | A+C |
| 7 | 高级键 CLI 可见、设置页默认隐藏（`advanced` 标记生效） | A+B |
| 8 | `uninitialized` 时不暴露记忆工具，其余功能正常 | A+B |
| 9 | `bash scripts/check.sh` 全绿 + `uv run aris serve --dry-run` 通过 | A |

**扮演体验不测**：只验收依赖模型基础能力与提示词的部分（抽取条数合理、要素齐全、JSON 可解析、
compact 五节齐全、两周记确实调用写工具），不验收「像不像」。

**测试成本口径（`MEMORY.md` §11，T21 落地）**：

- 抽取回归样例（正例条数 / 要点对上、反例 0 条）**默认不进 CI、本地默认不跑**，用本地小模型
  （如 miniCPM5-2B）手动跑；
- PG / embedding 类集成测试**只在 beta / 正式渠道跑**（alpha 不跑），模型缓存控带宽，fork PR 不跑。

**降级硬约束（`MEMORY.md` §16）**：本批任何功能**都不得以「存在决策模型」为前提**。

| 场景 | 有决策模型 | 没有时 |
|---|---|---|
| 实体去重 | 候选对布尔（阈值 0.7） | 归一化 + 向量相似度（**地板 + 偏移**，默认按 0.85 起） |
| 事件重要度 | 不依赖决策模型（抽取时主模型同一次调用打分） | 同左 |
| 自动 `memory_recall` | 概率触发 | 固定随机间隔 + 空闲条件 |

`decision.mode` **首次启动默认 `off`**，单 LLM 也要能跑；**不做主模型兜底**（逐条判断成本太高）。

## 9. 契约正文（自 `v1.0.0-plan.md` 搬入，一字未改）

> 搬入原因：v1 文档结构要求「plan 只做总纲，契约正文住在 `Sx`」。
> **本段是契约原文**；记忆语义以 `docs/forAiDoc/MEMORY.md` 为准，二者冲突时以 `MEMORY.md` 为准。

### §4.26 历史界面（小会话 / 大会话）

**定位**：独立 `/history` 页（Dashboard 区），**只读**浏览；WebChat 只管当前会话，两者不混。
`WEBUI.md` 里「对话历史页面 = 占位页」一句由本节取代。

**布局（`1/3` / `2/3` 都指去掉侧栏后剩下的面积）**：

- **左 1/3 = 列表，右 2/3 = 详情**；右侧再上下半分：**上 = 消息，下 = 事件与笔记**（仅大会话视图有下半）。
- 左栏**顶部一行**：角色下拉 + 「小会话 | 大会话」分段切换（与 `Dashboard | Chat` 同款控件），
  下面才是列表。角色选择不借侧栏，历史页自包含。
- **响应式**：桌面按 1/3 + 2/3 左右分；**手机端不左右分，改成从上到下竖排**
  （角色 / 切换 / 列表 → 消息 → 事件与笔记），列表与详情用「进入 / 返回」推进。

**小会话视图**：

- 左列表：该角色的 `chat_sessions`，按最后活跃倒序，keyset 分页每页 **30**；一行 = 开始时间 /
  最后活跃 / 消息数 / 涉及来源；**当前会话置顶并标「当前」**。
- 右上：该会话 `chat_messages` **展示按 `seq` 正序**、默认停在最新处；向上滚动按 `seq < ?` 取更早，
  每页 **50** 条；**DOM 只保留最近 300 条**，超出裁掉顶部。
- 右下：**空**——小会话视图不显示事件与笔记。
- compact 行照常显示为分隔，被覆盖段默认折叠（§4.4）；`kind=assistant` 行带 `tools` 时在气泡下渲染
  小标签（工具名 + ✓/✗），**不展开参数与结果**。

**大会话视图**：

- 左列表 = `memory_conversations`（按需重算，口径见 §4.7），按时间倒序；一行 = 时间范围 / 活跃时长 / 消息数。
- 右上 = 该段内**全部消息**（跨多个小会话），**展示按时间正序**、默认停在段尾；向上滚动按
  `occurred_at < ?` 取更早，页大小与 DOM 上限同小会话视图；小会话切换处插分隔「— 会话 <起始时间> —」。
- 右下 = 上「事件」+ 下「笔记」，都只读：
  - 事件 = `memory_entries`（`kind=event`）里 `occurred_from` 落在段内的条目，按时间倒序；
  - 笔记 = 该角色 `notes.sqlite` 里 `created_at` 落在段内的笔记，按 `updated_at` 倒序。
- 「查看该段的会话」= 切到小会话视图并选中段内第一个会话（不另开页）。

**过滤与检索**：

- 两视图共用三个过滤器：**来源**（`source` 的账号 / 聊天 / TUI / autorun）、**时间范围**（`occurred_at`）、
  **说话者**（`speaker`）。
- **不做关键词检索**（2026-11-13 定）：v1 不给 `chat_messages` 建全文 / `pg_trgm` 索引，也不做搜索框；
  跨会话搜索留 v1.x。

**只读**：不提供继续对话、不提供删除；当前会话只标「当前」，**不给「回到当前会话」按钮**（回 Chat 自己点）。

**数据归属**：

- 小会话、消息、工具标签：chat 模块的服务（`chat.*`），keyset 分页在服务里做；
- 大会话段、事件、笔记：memory 模块的服务（`memory_conversations` / `memory_entries` / `notes.sqlite`）——
  历史页**不直接读记忆库、也不直接开 `notes.sqlite`**；
- 路由只经 `core.call`，不 import 模块内部。

**深链**（`?session=&seq=`）：**v1.x**，v1 不做。

---

### §4.21 上下文压缩（compact）

> **术语澄清（2026-11-20）**：`compact` 只指**压缩操作**（把真实历史收成一条
> `kind=compact` 的摘要）；context 到达阈值时触发的自动动作也是「compact」。
> 区别不是两套规则，而是两种入口：① 自动 compact = 上下文接近上限触发；
> ② 手动 compact = `/#new` 主动触发（见 §4.2）。compact 之外不再有「压缩触发」的其他名字；
> 触发条件说「阈值」或「context 达到上限」即可。没有 `/new`；新会话 = `/#new-s`
>（平台需管理员，TUI 无限制），不是 compact，见 §4.2。
> 含义见 §4.2。

- **触发方式可配**（`<data>/config/compact.toml`）：
  - `mode = "two_tier"`（默认）：`ctx > large_context_threshold` 时按 `large_context_target` 压缩；
    否则按 `small_context_ratio × ctx` 压缩。默认 `large_context_threshold = 236_000`、
    `large_context_target = 200_000`、`small_context_ratio = 0.85`。
  - `mode = "ratio"`：只按上下文占比决定，`ratio` 默认 0.85。
  - 任何比例上限 **0.95**，超过视为配置错误（不静默取默认）；
    两档模式下若 `small_context_ratio × large_context_threshold` 与 `large_context_target` 偏差 > 5%，保存时给 warning。
  - 触发阈值还要预留输出空间：实际阈值 = `min(配置阈值, 上下文上限 − 最大输出预留)`。
- **触发检查**：每轮请求前，用上一轮 provider 实测 usage + 本轮增量估算判断；被 provider 拒绝超长时按比例回退（85/70/50/35%）。
- **保留尾部原文**：默认 6 条（可配 0~20）。
- **小会话总结 = compact（2026-11-03 定）**：compact 产物就是小会话摘要，不另起一次总结调用；
  **大会话总结 v1.0 不做**（大会话定义与时间轴查看保留，见 §4.7），事件抽取挂在 compact 与跨日/阈值兜底上。
- **摘要调用**：独立一次 LLM 调用；成功才替换。失败语义见下方「compact 摘要 = 第二次调用」。
- **手动触发（2026-11-01 定）**：`/#new` 复用同一流程——① 事件总结写记忆 → ② compact 摘要；
  不是清空会话，也不是另写一套逻辑。**强制开新会话是 `/#new-s`**，两者语义不同，见 §4.24。- **递归防护（必须）**：compact 摘要、事件总结、记忆抽取这类**维护调用**必须带 maintenance 标记，
  **跳过“请求前 compact 检查”**，否则总结调用自己会触发再次压缩（无限套娃）；
  维护调用也不计入轮次统计、不触发新的回合与 autorun。
- **重组顺序**：system + 记忆块 + 摘要 + 尾部原文 + 后续新消息（与既有定案一致）。

**事件抽取 = 第一次调用（2026-11-10 定）**

- **位置**：阈值触发 / `/#new` 时先 ① 事件抽取、再 ② compact 摘要；两次都在回复前（v1 阻塞）。
- **输入**：当前 history 去掉尾部 N 条——就是本次 compact 要吞掉的那段。**不从 DB 回读原文、不设水位线、
  不分块**（工具查实体表不算输入回读）；事件抽取不是两周记，只看当前上下文。
- **上次摘要**：若这段里含上一次的 compact 摘要，用明确分隔标出「这是你之前的摘要，只作前情，
  不要重复抽取」；尾部 N 条本轮不抽、不压，留在 history 里，下一轮再处理。
- **实现**：走标准 `AgentLoop`，**不是 one-shot**——DeepSeek 等 OpenAI 兼容 API 要求 `tool_calls` 后
  必须回传对应的 `tool` 结果（DeepSeek 还要带 `reasoning_content`，否则 400），不能跳过；因此工具执行后
  必然还有一次请求收尾。维护工具集 = `memory_find_person`（查重 / 对齐实体）+ `memory_write_events`
  （批量写缓冲）；`max_rounds` 默认 4；结束文本丢弃；缓冲在循环完整结束后一个事务提交，中途失败丢弃缓冲。
- **输出**：events + facts 由 `memory_write_events` 批量写入（可多次调用）；schema 见 `MEMORY.md` §9.5。
- **失败**：走正常 LLM 重试 / fallback 链；**全部失败就整轮失败**（不 compact、不回复），原文保留，
  下一轮重试；更复杂的回落留 v1.x。
- **大窗口保护**：单次事件条数上限默认 **60**（可配），提示里要求优先保留重要事件，超出丢弃并记日志，
  避免输出被截断导致 JSON 解析失败。
- **代价**：第一次阈值时输入可能很大（~236k）、输出长、耗时长；之后每次只处理上次 compact 之后
  尚未抽取的部分（加上被围栏的摘要），不会重复膨胀。

**compact 摘要 = 第二次调用（2026-11-10 定）**

- **位置**：① 事件抽取之后、回复之前（v1 阻塞）；`/#new` 同流程。
- **输入**：与 ① **同一段**（history 去掉尾部 N 条），**含上一次的 compact 摘要**——所以本质是**滚动合并**，
  不是「再摘要一次」。提示词按「合并重写」写：新对话优先，旧摘要里仍成立的保留，被纠正或不重要的可删
  （学 opencode 的 update 模式，专治滚动合并越滚越大）。
- **尾部保留**：按**对话消息**计 6 条（0~20 可配）。`history` 只含 `system / user / assistant 最终回答`，
  工具中间轮**不进 history**（`behavior/loop.py`：中间轮只在循环内存在），因此不会出现「tool 结果没有
  前驱 `tool_calls`」的 400，也不需要轮次对齐。
- **长度**：**不设数字上限**。学 opencode 用写法约束代替——短句、单行条目、不写大段、不嵌套列表、不写前言。
  撞到输出上限就接受，记 warning（截断的摘要也比砍掉整轮好；重试只会拖住回复）。
- **结构**：**不做模板校验**，五节缺了就缺了，接受并记 warning。
- **空输出 = 失败**（不能让摘要变成空，否则等于把历史清空）。
- **失败**：走正常 LLM 重试 / fallback 链；**全失败就整轮失败**（不 compact、不回复），下一轮重试；
  更平滑的回落（只压缩不抽取、标记待补等）留 v1.x。
- **重试幂等**：① 成功、② 失败会整轮重来，同一段会被抽第二遍。用确定性
  `extract_key = hash(cid, 区间首条 message_id, 末条 message_id)` 防重——重跑时**先删同 key 的抽取产物
  （且 `updated_by='extraction'`）、再写新的一批**，一个事务；即「直接覆盖上一次」。
- **摘要消息的角色**：**一条 `user` 消息**，开头 `[记忆·对话摘要]`，插在尾部原文之前；**不另加 assistant 确认**。
  理由：同角色连续不是协议限制，而概率回复下 `user` 连发本就是常态；
  标记让它与 `[记忆·关键]` 等注入块同语义——「系统给的记忆，不是对方说的话」（`MEMORY.md` §6.1）。
- **结构化、不自述**：摘要是给模型用的要素，不是给读者看的回忆录（`MEMORY.md` §9.2「叙事给人看，
  要素给模型用」）——条目式，用名字与绝对时间，不写「我 / 你」，不写前言。

**摘要提示词（学 AstrBot 的 Markdown 严格结构，内容改成 Aris；五节 = `MEMORY.md` §9.2 的统一要素）**：

```text
下面是你需要整理的材料。请把它们写成一份给模型续聊用的结构化记录。

## 输出格式
用 Markdown，按以下小节输出；没有内容的小节写“（无）”。每节一行一条。

### 这段时间发生了什么
- 

### 对方近况与状态
- 

### 约定与承诺
- 

### 关系与情绪变化
- 

### 未完成的事
- 

## 写法
- 用名字写「老张」「{角色名}」，不写「我 / 你 / 用户 / 对方」；
- 每条带绝对时间，格式 `2026-11-10 21:03`；
- 一行一条，短句；不写大段、不嵌套列表、不写前言；
- 只写事实与明确的情绪，不编造；不提及“压缩”“摘要过程”。

<之前的摘要>
{previous_summary}
</之前的摘要>

<之后的对话>
{new_dialogue}
</之后的对话>
```

- **合并要求**：第一次 compact 没有 `<之前的摘要>` 段，直接省略该段与这条要求；之后每次都有——
  新对话优先；旧摘要里仍然成立的内容保留，被新对话纠正、已经不再重要的删掉；只返回合并后的正文，
  不要复述这两段的原文。

### §4.8 角色系统

**载体（2026-11-08 定）**：一个角色 = `<data>/characters/<cid>/` 目录，只保留两类文件：

| 文件 | 内容 | 谁写 |
|---|---|---|
| `prompt.md` | **完整人设 / 系统提示词正文**（单一文件，整段可编辑） | 前端 / CLI |
| `character.toml` | **配置**：`name`、记忆库绑定、模型 / 两周记模型、思考档位、报错文案 | 前端 / CLI |

- **不再有** `worldview.md` / `relations.md` / `growth.md`：世界观、人际关系、成长轨迹由**泛记忆系统**
  近似承担（`MEMORY.md` 的实体 / 事实 / 事件与人物卡），角色目录只回答「这个人是谁」。
  早期把它们做成三个只读 md 是冗余的，2026-11-08 推翻。
- `prompt.md` 只放人设正文；工具提示 / skills 菜单仍由 `BehaviorRuntime.system_prompt()` 在运行期追加，
  不写进文件。原文即最终 system prompt 的人设部分，所见即所得。
- **报错文案角色级覆盖（2026-11-22 定）**：`character.toml` 可选 `error_text`（字符串，可空）；
  非空时覆盖全局 `settings.llm_error_text`，空 / 缺键用全局。只影响「本轮无法完成」的提示，不影响日志。
- **迁移（S10 一次）**：现有 `character.toml` 的四段人设 `intro / personality / tone / boundaries`
  加上三个 md 里的非空内容，按当前 `CharacterProfile.system_prompt()` 的顺序渲染成 `prompt.md`；
  `character.toml` 只留配置字段。新目录直接建 `prompt.md`。
- **示例对话（few-shot）**：v1 不做；v1.x 参考 AstrBot 的 `begin_dialogs`（人设 + 一组示例对白）再评估，
  避免 v1 又加一套结构化字段。

**cid（唯一标识）**

- 创建后**不可改**；改名 / 改人设只动文件内容，不动目录名；数据库只存 `cid`。
- 手动填写时校验（2026-11-08 定）：`^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$`，**允许大写、允许数字开头**；
  不得是 `.` / `..` / 保留名；**必须拒绝路径分隔符与 `..`**——现在 `CharacterStore.create(cid=...)`
  一个字符都不校验，S10 一开入口就是目录穿越（`cid="../../x"` 会写到 `<data>/` 外），**开入口前先补校验**。
  允许大写后必须做**大小写不敏感查重**：`Aris` / `aris` 在 macOS / Windows 会撞成同一个目录，
  创建时命中已有 cid（忽略大小写）直接拒绝；自动生成仍用 12 位小写十六进制
  （`uuid4().hex[:12]`，与现有 `fef3fc830e44` 同规格）。
- **去掉旧规则「不能以数字开头」**：十六进制首位约 62% 概率是数字，与自动生成冲突；
  `cid` 只当目录名与参数用，不当 TOML 键也不当 Python 标识符，没有理由排除数字开头。

**生命周期（S10 开工先补入口，2026-11-08 定）**

- **创建入口**：CLI + WebUI 都做。CLI `aris character new` **默认交互式**（逐项问名字 / 人设 / 记忆库策略 / cid），
  也允许参数化；参数化时支持 `--persona-file <path.md|.txt>` 导入设定。WebUI 创建页同样支持
  导入 `.md` / `.txt` 作为人设，避免只能手打长文本。
- **改名 / 改人设**：改名只动 `character.toml` 的 `name`；改人设只动 `prompt.md`。
- **列表 / 选定**：`character.list` / `character.resolve`；`cid` 该必填的地方一律显式传，
  防止静默串号（已有行为）。
- **删除（软删除）**：目录移到 `<data>/characters/.trash/<cid>-<时间戳>/`，**记忆库保留**；
  平台绑定立即清除；WebUI 可恢复或彻底删除。彻底删除时再单独确认「记忆库是否一并删除」，
  默认不删。

**平台绑定（2026-11-03 定）**

- 平台绑定以 `platforms.toml` 的 `[[accounts]].cid` 为唯一真相源（T16 定 A）：一个实例只有一个
  `cid`，「一实例一角色」由结构保证；角色侧不存镜像，`character.platform_ids` 现算。
- 未绑定实例的角色不会收到平台消息，但仍可从前端对话。

**默认角色**

- **只在首次启动播种**（从未创建过任何角色时，幂等）；用户删光后**不再自动复活**，
  角色列表空着并给创建引导。判断依据用持久标记（例如 `<data>/state/characters.json` 的
  `seeded = true`），不靠「目录是否为空」——否则删光就会重新播种。

**头像（v1.0 不做，整体推后到 v1.x；2026-11-11 定）**

- v1 只在 WebChat / 角色列表保留**展示位**（圆形占位），不做上传、裁剪、显示，也不读写头像文件。
- v1.x 实现时用 `<data>/characters/<cid>/avatar.<ext>`，随角色目录走；删角色时跟目录一起进 `.trash`，
  备份自然覆盖。将来 Live2D 可能部分取代头像，但文件仍留在角色目录。

**多角色同时运行（2026-11-08 定）**

- 每个角色**独立会话、独立串行队列**，文字消息可以同时处理；同一角色内仍严格串行、不并行改历史。
- **音频允许并发（语音批次落地，不在 v1）**：每个角色独立 TTS 队列 + 全局混音器，默认**不 ducking**、允许重叠
  （对齐 Neuro / Evil 会互相抢话的表现）；需要安静时可配强制串行，但默认并发。
- **角色间对话**：把对方的发言作为「对方说的话」**互相注入**彼此会话；记忆仍各存各的，不共享库。
- **模型不硬绑角色（2026-11-18 修订）**：全局有一个**默认模型**；角色可以**设置自己的模型**
  （`character.toml` 记一项），设置后**实时切换**，未设置的角色用全局默认。模型本质是语言能力，
  不按角色独占；同一本地模型被多个角色指向时按多 session 共享，能力不够就 `model_busy`。
  命令入口沿用会话内切换（现有文档写 `/#model`，命名统一时一并处理）。
- **2026-11-17 追加**：上述定案基本保留；**WebChat 群聊暂不做、暂不设计**；
  **全双工模型适配随 §4.28 移出 v1.0**（v1.x）。已定约束（v1.x 沿用）：**同一个模型同时只运行一个实例**；
  多角色复用同一实例时，按 `supports_multi_session` 决定多会话；不支持就 `model_busy`。**不为每个角色单独微调模型**：人格靠 `prompt.md` + per-session
  instructions，音色靠 voice / ref_audio；Neuro / Evil 的「两个微调实例」只作参考，不是 Aris 的目标。

**多人格 = 多个人**：各自会话、各自记忆，互相当成不同的人；不做人格分裂。

### §4.7 记忆系统（memory / memory-lite）

**对外名称**：**AMS**（`Aris Memorate System`，2026-11-03 定名、2026-11-16 改名）——三段各有职责：
`Aris` 归属、`Memorate` 是名、`System` 是品类；全称只在 `MEMORY.md` §0 展开。只作对外文案（文档、发布说明、关于页）；
代码、CLI、配置与**界面导航**仍叫 `memory` /「记忆」（设置页 tab 就是「记忆」）。定位是
「经历在角色身上留下的痕迹」，不是检索工具。

**定位**：同一套记忆系统，两个存储后端；**工具面、内容语义、注入规则、权重/衰减、总结流程完全一致**，
只在存储与检索实现上不同。后端是**记忆库的属性**，不是全局配置。

| 后端 | 存储 | 检索 | 适用 |
|---|---|---|---|
| `memory`（full） | PostgreSQL + pgvector | 向量 + 关键词 | 常规/大规模 |
| `memory-lite` | SQLite（stdlib，零外部依赖） | **仅 FTS5 关键词**，**不做 embedding** | 低配设备（移动端 v1 是瘦客户端，见本节末） |

- **lite 不做向量**：需要语义检索就用 `memory convert` 转成 full（重建向量）；反向转换丢弃向量、文本不丢；
- **不做自动转换**：两个库后端不同也允许并存；给角色换库 = 换一份记忆（相当于换成别人的记忆），
  不换后端，角色系统不决定后端；
- **不默认初始化**：首次启动不建任何记忆表；创建角色时选择「不创建记忆 / 创建新记忆库（选后端）/
  使用已有记忆库」，**保存后才初始化**；无库时模块状态 = `uninitialized`（不是关闭、不是错误），
  允许“只想启动看看界面”的用户正常使用其余功能。**知识库同理**（见 §4.9）。
- **记忆库元信息 = 库自描述（2026-11-07 定）**：每库内部单行 `memory_library`（full 在该库 schema、
  lite 在 SQLite 文件内），不设全局注册表；`character.toml` 只存 `library_id`，物理位置
  （`mem_<id 前 12 位>` / `<data>/memory/libraries/<id>.sqlite`）由 id 推导；结构迁移逐库记在库内
  `memory_migrations`，不用全局 `store_schema_migrations`。契约见 `MEMORY.md` §1.1 / §10。
- **重要性在编码时定（2026-11-06 定）**：抽取时模型标「重要」（`importance ≥ 0.8`，可配）→ 直接进
  「重要」预设（`weight = 2048`、H = 73 天），**立刻常驻**；没标的中期（128 / 14 天）。
  **检索不改 `weight`**：真实命中只重置 `last_reinforced_at`、累加 `hit_count`（续命）；
  兜底检索与随机回忆连时钟都不重置。原「命中 +128 累加」已废——数值上它是中期到 512 的唯一路径，
  会让「被搜几次」压过「模型说重要」。
- **晋升（2026-11-06 调整）**：中期记忆在 30 天内被真实检索覆盖 **≥5 个不同自然日**（可配 5~7）→
  晋升长期（`weight` 256、H 73）；**止步于长期**，不会变成「重要」；自动随机回忆 / 兜底检索不计入。
  晋升写在命中那条写库路径里（一次性 `UPDATE`），不引入定时任务。细节见 `MEMORY.md` §1。
- **印象层（2026-11-06 定）**：新增 `facts` 事实表（一条 claim：主体 / 谓词 / 对象 / `confidence` /
  `source_kind` / 有效期 / `status`），**取代原 `relations`**——关系就是「对象是实体的 fact」，
  同一条信息只存一处；每条带 `evidence` 可回原文，`inferred` 默认不进常驻注入。
  人物卡 `[记忆·人物]` 由槽位段（facts 投影）+ 自由段（角色自述 ≤150 字）组成，取代原「关系摘要卡」；
  对话对象可能不止一个，按人各一张。事件加可选 `mood`（七档预设 + 允许自拟短词）。
  契约见 `MEMORY.md` §5 / §6.1。
- **大会话保留、大会话总结不做（2026-11-03 定）**：大会话（按消息时间戳聚类）用来**判断哪段时间在做事、
  哪段时间空着**，WebUI / CLI 提供时间轴查看；v1.0 暂不为它产出对话总结。
  **聚类口径（2026-11-13 补，MEMORY.md §9.0 的「停止条件宽松」落成数）**：数据点 = `chat_messages` 里
  `kind = user | assistant` 的 `occurred_at`（`system` / `compact` 是派生行，不制造虚假活跃点）；
  按 $d^2_{12}=\frac{m(n-m)}{n}(\bar x_2-\bar x_1)^2$ 取最大值处切分（1D 下即最大间隔处），递归切到
  **段内最大间隔 < 2 小时**为止；结果物化在 `memory_conversations`，**按需重算**（打开历史页 / 调时间轴时，
  若该 cid 的段没盖到最新消息就同步全量重算，幂等；不引定时器）。
- **总结产物**：v1.0 只有 **compact 摘要** 与 **两周记**；小会话总结就是 compact，不另起一次调用。
- **两周记的两个开关（2026-11-13 定，同日改口径）**：生成与注入**不并列**，而是「总开关 + 子开关」——
  - `memory.toml` 的 `fortnightly.enabled`（**默认开**，总开关）：关掉 = **彻底不用两周记**——
    不再生成新篇、已有篇**不注入**、`memory_search` 的 `refined` 通路也**不再命中**两周记
    （查询一并关闭，避免「关了还搜得到」的困惑）。表与旧记录保留，重新打开即恢复。
  - `inject.fortnightly`（**默认开**，子开关）：只在总开关开启时有效；关掉 = 不注入常驻上下文，
    仍可经 `memory_search` 检索（要的是「算子项」而不是「关整个功能」）。
  - 设置页复用「勾上父项才显示子项」的既有机制：总开关关掉，生成侧子项（窗口判定、字数上限）
    与注入开关一起隐藏。
  - `MEMORY.md` 由开发者维护；本轮经开发者同意，两个键直接补进该文档。
- **两周记的执行位置（2026-11-22 定）**：
  - **不建聊天会话**：不写 `chat_sessions`、不进历史页、不参与空闲轮换；上下文只在内存里，跑完即丢，
    只把正文落 `memory_entries(kind=fortnightly_journal)`。因此不需要为它加 `kind` 列 / 条件索引，也不会和当前会话抢 `active`。
  - **轮末、chat 串行队列内、同步跑**：回复写完且 PG 提交后执行；下一条消息排在它后面。
    不做后台任务、不做独立调度器、不做「空闲锁」。14 天一次，通常几十秒。
  - **触发判定**（同一位置）：总开关开 + 窗口内活跃天 ≥14 + 窗口内至少有一条 compact / 事件；
    窗口起点 = 最近一篇两周记（`fortnightly_journal`）的时间（**直接查表，不另建状态表**）；无原料则跳过、不动锚点。
  - **退化**：5 分钟内输入 >15 条（密集）→ 本轮跳过，下一轮轮末再看；刚失败过 → 进程内冷却 1 小时；
    轮末检查本身在内存里 1 小时节流一次。与随机回忆撞车时两周记优先。
  - **活跃天**按进程本地时区切日，不新增时区配置。
  - **工具与隔离**：只暴露只读记忆工具（`memory_browse` / `memory_open` / `memory_search`），
    时间范围 = 本窗口；带 maintenance 标记（跳过 compact 检查、不计轮次、不触发 autorun / 新回合）；
    `max_rounds` 默认 6（`fortnightly` 段）。失败只记 warning，**不发报错文案**。

**memory-lite 存储与检索规则**：

- 逻辑表与 full 一致（entries / sessions / messages / entities / facts），SQLite 方言：
  时间用 ISO8601 TEXT、JSON 用 TEXT、不建向量列；
- 提炼物与原文**分表**（避免大行拖慢页缓存）；
- 全文检索用 **FTS5 + trigram 分词**（中文 3 字切分，短词回退 LIKE）；排序 = BM25 + 权重 + 时间新鲜度；
- **不做全表计算排序**：注入查询先按时间/kind 过滤出小候选集再算 `w_eff`；列表页用 keyset 分页
  （`WHERE occurred_from < ?`），不用 OFFSET；
- pragma：WAL、`synchronous=NORMAL`、合理的 `cache_size`、`temp_store=MEMORY`；启动轻量 `ANALYZE`；
- 维护**事件驱动**：无后台调度器；衰减惰性计算（连续曲线，无台阶）；事件抽取挂在 compact 与跨日/阈值兜底；手机被杀也不丢数据。

**互转**：`aris memory convert --to memory|memory-lite`；中间格式 JSONL（每行一条记忆 + 来源 + 事实）；
先备份、后导入、向量重建；WebUI 红色确认。
**阻塞式用户命令**（2026-11-20 定）：**先备份 → 停写 → 转换 → 校验 → 恢复**；**不能后台进行**
（新数据会冲突），单进程单实例天然互斥。

**图 / 事实层（GraphRAG）**：full 与 lite **同一套实现**（2026-11-06 定）——`memory_entities` / `memory_facts` / `memory_event_entities`
都建、都维护；**不砍表、不砍查询，只砍递归 CTE**（v1 的图查询只有一跳，普通 JOIN 够用；多跳/社区摘要本来就不做）。
lite 没有向量 → 实体消歧退化为归一化 + `aliases` 精确匹配 + 人工合并，所以 `aliases` 是抽取硬要求。
人物卡是可选增强（`inject.people_card`，默认开、两个后端共用），有效槽位 <2 自动不渲染。
**归属（`is_owner`）可选**：同一 `cid` 至多一个、可以没有，只标「这个角色属于谁」，不参与
「当前发言人」判定；当前发言人由消息信封 `speaker` 经 `memory_identities` 解析。见 `MEMORY.md` §5.1 / §10。

**原文保留与检索（2026-11-08 定）**

- **原文全量保留并向量化**：逐条原文归 `chat_messages`（含 `speaker` / `kind` / `source`），
  JSONL 另留一份完整档；记忆库**不再存逐条消息**，只存 `memory_chunks`（语义块，自带正文 +
  `source_ref` 溯源）并写 embedding（块表带 `embedding_model` 与分块 id）。摘要 / 事件 / 事实都是派生，
  删它们不动原文。见 `MEMORY.md` §7 与 §4.4「上下文存储」。
- **`raw` 检索 = 向量 + 关键词混合**：向量 ANN 取候选 + 关键词（`pg_trgm` / tsvector）取候选 → RRF 融合，
  返回块原文；**禁止裸 `LIKE '%词%'` 全表扫**（**角色笔记例外**：500 条 / 2 MB 上限，§4.7 就按 `LIKE` 扫）。
  lite 走 FTS5 + trigram（§13）。
- **性能边界**：原文块按话轮切，工具超长输出可在切块时排除（原文仍保留，只是不向量化）；
  写入 embedding 成批做（挂 compact / 回合结束），不逐条调用。换 embedding 模型必须影子表全量重建。
- **检索参数可配但默认隐藏（2026-11-08 定；2026-11-22 并入「高级记忆参数」总开关）**：`memory.toml` 的
  `[retrieval]` 暴露 `rrf_k`（默认 60）、`weight_lambda`（默认 0.7）、`mmr_lambda`（默认 0.7）；
  设置页默认不显示，打开记忆 tab 的「高级记忆参数」后才出现（见 §3.3）。CLI 用
  `aris config show memory` 可见；不把中间分做成用户可调项。
- **不做「记忆强度」预设（2026-11-11 定）**：配额 / 阈值 / 晋升窗口 / 人物卡上限 / 注入条数等
  直接给 `memory.toml` 键，不包装成「轻 / 标准 / 深」档位——多一层预设就多一份要同步的真相。
  仍写死的参数清单见 `todolist.md`「给予用户更多可设置项」。

**用户可设置项（2026-11-22 定）**

- 给键的原则：**用户真会改、且改了不会搞坏内部实现**；数值全部是扁平键，**不套预设**。
- 下面这些键**默认在设置页隐藏**，由「记忆」tab 的一个「高级记忆参数」开关统一放出（打开弹风险提示，
  状态存 `<data>/state/ui.json`，不是配置项；原「高级检索参数」开关并入这一个）。CLI 用
  `aris config show memory` 照常可见。

| 键 | 默认 | 说明 |
|---|---|---|
| `weight.important_threshold` | 0.8 | 抽取时判「重要」的门槛 |
| `weight.promote_window_days` / `weight.promote_distinct_days` | 30 / 5 | 中期→长期（后者限 5~7） |
| `inject.key_max` / `event_max` / `event_days` / `event_fallback_count` | 7 / 10 / 14 / 5 | 注入条数与窗口 |
| `inject.people_max` / `people_block_max_chars` | 6 / 900 | 人物卡张数与整块长度 |
| `retrieval.rrf_k` / `weight_lambda` / `mmr_lambda` | 60 / 0.7 / 0.7 | 已定 |
| `retrieval.fallback_hours` | 6 | 兜底主动检索间隔（4~12） |
| `retrieval.random_recall_hours_min` / `_max` | 2 / 6 | 随机回忆间隔 |
| `card.collapse_below` / `prominent_count` | 20 / 15 | 折叠阈值、重要角色数 |
| `extract.max_rounds` / `max_events` / `trigger_rounds` | 4 / 60 / 10 | 抽取循环、单次事件上限、未总结轮次 |
| `notes.max_count` / `max_chars` | 500 / 4000 | 已定 |
| `storage.retention_days` / `hits_retention_days` | 7 / 90 | 旧向量表与 `memory_hits` 保留 |
| `fortnightly.max_rounds` / `max_chars` | 6 / 1200 | 维护循环与正文长度（注入不再另设长度键） |

- **继续留常量**（改了就出问题或属于算法本身）：消失阈值 `8`、关键阈值 `512`、封顶 `2048`；
  三条半衰期预设（重要 2048/73 天、长期 256/73、中期 128/14）；注入每条的 80 / 60 / 300 / 150 / 40 字
  （条数已可配，单条长度属提示词内容规范）。

**角色笔记（2026-11-10 定；2026-11-13 简化）**

- **归属**：每角色（`cid`）一份，存 `<data>/characters/<cid>/notes.sqlite`（独立 SQLite，**不进记忆库**）：
  切 full / lite / 换库都不丢，随角色目录一起备份、一起软删除；不依赖记忆库是否已初始化。
- **形态（2026-11-13 砍标题字段）**：一条笔记 = **一段纯文本，第一行即标题**（工具描述里写一句「第一行会被
  当作标题」，不再有独立 `title` 字段）；短笔记一行就够，不必为「标题 + 正文」凑两段。
- **检索（2026-11-13 砍 FTS5）**：**不用 FTS5、不做 trigram 分词**，直接 `content LIKE '%kw%'` 全表扫
  （上限 2 MB 量级，毫秒级），命中按 `updated_at` 倒序。理由：500 条 / 2 MB 上 FTS5 无性能收益，
  只多一张虚表、三个触发器和一条查询路径；**不用向量**（向量是语义检索，两回事）。
- **上限**：`memory.toml [notes]`，默认每角色 **500 条 / 单条 4000 字**（含首行标题），可配；超限直接拒绝并提示，不静默截断。
- **工具**（记忆系统的**常驻工具**，不是 skill，4 个）：`memory_note_write(note_id?, content)`（无 id 新建、
  有 id 更新）、`memory_note_read(note_id)`、`memory_note_search(query?, limit?)`（空 query = 按更新时间列最近）、
  `memory_note_delete(note_id)`。
- **时间字段**：`created_at` / `updated_at`（ISO8601 TEXT）供大会话视图归段，但**工具默认不返回时间**，
  模型明确要看时才给（WebUI / CLI 列表照常显示）。
- **v1 不自动注入**：只由模型按需调用；重要度 / 置顶 / 自动注入留 v1.x 再议。
- **入口**：WebUI 记忆页加「笔记」tab（列表 / 搜索 / 编辑 / 删除）；CLI `aris memory notes list|search|show|edit|remove`。
- **表**（每角色库内自带 `schema_version`；`cid` 不进表——库文件路径已经编码了它）：

```sql
character_notes (
    note_id text PRIMARY KEY,
    content text NOT NULL,            -- 第一行即标题，不单列
    created_at text NOT NULL,         -- ISO8601
    updated_at text NOT NULL
)
```

- 旧的 `src/aris/behavior/skills/note/` 是早期测试 skill，**v1 前删除**；它写的 `<data>/notes/`（一个测试文件）
  已于 2026-11-13 清理。

**人物卡重要度与防污染（2026-11-10 定）**

- **卡是派生的**：`memory_entities` 仍只表示身份（名字 / 别名 / 平台 id）；**有事实 或 有直接对话**才算有卡。
  纯提及只建身份、不建卡——人物页天然只有真正认识的人，路人不会污染列表、不会进前 15、不会占注入名额。
  「有没有卡」由查询现算，**不存字段**，所以不会漂移。
- **重要度**：`memory_entities.importance`（0~100 整数），**每张卡都有**；模型可标、用户可改。
  初始分按来源：主人 **80** / 有直接对话 **50** / 只有事实 **30**；`importance_source = default | model | user`
  只用于 UI 显示「谁设的」，**不做写入保护**——谁后改谁生效。
- **没有状态机**：不设 stub / active / archived。列表按重要度降序；低于阈值（默认 **20**，可配）折叠进「其他」组，
  可展开。这是**视图**，不是数据库状态；长期没互动分数自然低，就待在「其他」里，随时搜得到。
- **注入**：当前发言人完整卡 + 固定卡 ≤3 + 重要度前 3 的精简卡；总卡数 ≤6，按 `entity_id` 去重，顺序稳定保 KV cache。
  **主人保底前 3**：选卡时主人先占一个名额（卡有效才占；有效槽位 <2 仍按既有规则跳过）。
- **重要角色（前 15）**：只打「重要角色」标签，**不改变列表排序**；system prompt 给一份名字索引
  （名字 + 一句话标签），只在名单变化时刷新；`memory_find_person` 时前 15 加权。
  附加一条：抽取时人名能匹配前 15 的别名，**优先归并到那张卡**，减少裂卡。
- **人物卡全部可编辑**：印象、重要度、固定位、槽位事实都能改（用户 WebUI / CLI）；模型可改印象与重要度。
- **读工具**：新增 `memory_find_person(name, limit=5)`，返回 `entity_id` / 重要度 / 槽位 / 印象 / 最近互动；前 15 加权。
  这是补上「写完看不到、所以改不了」的闭环。
- **改事实工具**：新增 `memory_update_fact(fact_id, ...)`，**只改既有事实**（新事实仍只由抽取产生）；
  更正走「新行 + 旧行标 `superseded`」保留历史，返回新 `fact_id`；记 `updated_by = extraction | model | user`。
  防编造两条一起用：工具描述写「不确定就不要写」，注入的人物块注明「过往记录，可能过时，以对方当前所说为准」。
- **WebUI**：人物页默认显示有卡的实体，按重要度降序；「其他」折叠组放低分卡；可搜、可调重要度、可固定、可编辑事实 / 印象。

**移动端**：v1 **不做**；以后计划为**瘦客户端**（连远程/局域网后端做管理），iOS / HarmonyOS 现阶段明确拒绝。

**其余既有定案**：存储与 embedding 支持本地 / 外联；记忆按 cid 分区、角色互不串。
**内容模型与重审结论已并入 `docs/forAiDoc/MEMORY.md`**（2026-11-01 定稿）：由旧稿
（445 行，本机留档、不在仓库内）+ 2026-10-31/11-01 重审（M1–M65 + N1–N4 逐条结论）合成，**旧稿已丢弃、只保留新稿**，
作为唯一真相源（契约级，不含讨论过程；细节在 §6–§18）。


---
