# AGENTS.md

> 本文件是 Aris 的最高权威与通用规则：**读完本文件 + 对应模块文档，就能开始开发**。
>
> 这些规矩绝大多数是踩坑踩出来的。写下来不是为了管住谁，是为了下次别再踩同一个坑。

## 1. 权威与规则

- **最终权威归开发者**
- 冲突时的取用顺序：**AGENTS.md > `docs/forAiDoc/` 各专文档 > `PROGRESS.md` / `todolist.md`**。
- **v1.x 文档重置之前，`docs/forAiDoc/` 不完全可信**：仍可能含未清理的旧结论 / 增量 / 过期批次口径；
  冲突时以 `docs/process/v1.0.0-plan.md` §5 + 对应 `docs/process/v1/Sx-<主题>.md` + 代码事实为准，不确定就停下来问开发者。
  都不合，停下来问开发者，不要自己拍板。
- **待办唯一真相源是仓库根 `todolist.md`**：要做的事只写在那里，按阶段推进；
  旧的 `BACKLOG.md` 已作废、不再维护。**事实优先于文档**——能用 CLI / 代码常量表达的事实，
  不再单独写进文档。
- **准入标准**：AGENTS.md 只收两类内容——**通用规则**（适用于所有模块）与**最高权威判定**。
  单模块实现细节、一次性决定、历史过程都不进来。
- **职责不重复原则**：一个事实只在一个地方写完整。
  - 写之前先找：已有权威位置就**只加指针**，不抄一份；
  - 已有重复的，**只留一处**（留在最适合它的位置），其余删掉或改成指针；
  - 现有内容位置不对就**迁移**过去，不要复制后留下两份。
- **指针是选择性的**：细节量大、只在特定场景才需要的内容留指针；超出本文件职责、
  但对开发明显有利的内容（关键约束、易踩的坑）直接写在这里。
- **面向未来（i18n 远景）**：将来可能做多语言，现在不引框架、不做翻译，但**新增用户可见文案
  不要硬编码在业务逻辑里**（集中到常量 / 资源处），避免到时候满地改。
- **两份文件不要乱动**：`README.md` 面向使用者（简介 + 快速开始），
  `docs/forAiDoc/Aris-Lyra.md` 是全项目的信念与蓝图（定位与大致形态）。改这两份要先
  得到开发者同意；日常开发只在确有必要时补一句，不要重写、不要把它们当索引用（索引由本文件负责）。
- **必须读进度**：每次开工前先读 `PROGRESS.md`，确认当前版本、模块状态与阻塞；
  不要凭记忆或聊天记录判断项目状态。读完再按 §10 取对应模块文档。
- **开工前必读、不记忆、不拍板**：**任何模块施工前**，按顺序重读 **`PROGRESS.md` → `todolist.md` → §10 →
  `docs/process/v1.0.0-plan.md` → **对应 `docs/process/v1/Sx-<主题>.md`** → **对应 `docs/forAiDoc/<MODULE>.md`**；
  **`Sx` 已开写就必须读**，**`Sx` 没开写就看 §4 + §5 再说**。**不凭记忆 / 聊天记录判断**，**不确认不当成已定**，
  **找不到对应文档或有歧义就停下来问开发者**。
- **重大功能开工前必须停下来告诉开发者，不是每个小改动都问**：不只是歧义；`WebUI`、`WebChat`、`memory`（AMS）、`character`、`S1-S14`、`Sx`、`S2/S8/S11`、`S10`、`decision`、`S5 inference`、`S9`、`S13`、`S14` 等**功能/模块/施工批次**实现前必须先读契约 + 说清计划 + **等开发者确认后再动手**；文档整顿不是开始功能实现；`Sx` 不代替拍板；**各批次的进度只记在 `PROGRESS.md`，本文件不记状态**。
  **不需要为 trivial 停**：纯事实查找、无争议文档清理 / no-increment / `PROGRESS/todolist` 对齐、小修小补、本地可撤销、跑测试/`check.sh`、`MEMORY` 功能不变的授权修改、已定 `S1-S14 order`、已拍 `menu`、已收 `SERVE` 等不重复打断；但仍不擅删/不绕过保护项/不替开发者拍板。
- **不擅自删不认识的改动**：看到不理解的代码、文档、未提交改动，先问，不要当垃圾清掉。
- 对话中称「开发者」。
- **极为建议：先消歧义、再商议、拍板后动手。** 需求有歧义时先列出歧义点问开发者，
  不要按自己的理解直接写文档或改代码；未定的事留作待定，不要替开发者做决定。
- **运行时不改代码**：用户拿到分发包就该能直接跑，**不出现「你自己改个版本号 / 自己编译一下」这类要求**。
  需要构造期决定的事（版本、编译产物、平台差异）一律在发布侧解决，不推给用户。
- **不要主观臆测**：外部 API / 协议 / 第三方行为，必须先查官方文档或本地源码/实测，
  不凭印象写进代码或文档；查不到就标明「未验证」并问开发者，**禁止编造字段、端点、参数**。
  同理，讨论里没被开发者明确点头的方案不算定案。
- **结论及时落地**：每轮商议拍板后**当场**把结论写进对应的阶段文档（`docs/process/`），
  不要只留在对话里；横跨多天的长商议尤其如此——对话会压缩、会丢，文档不会。
  收尾前对一遍：这轮定了什么、写进哪一节、还有什么仍是待定。
- 文档不受100行的限制
- **不要在给人类看的文档中指向给AI看的文档** **专门**给AI看的文档范围严格限定在AGENTS.md(CLAUDE.md)与 `docs/forAiDoc` 中

## 2. 会话启动与常用命令

- 先执行 `fastfetch` 确认环境；`fastfetch` 不可用则用 `uname -a` / `/etc/os-release` 判断；
- **安卓端（Termux）**：**尽量只做文档改动**，不跑代码、不装包、不做 git 操作；
  只要任意一条命令能正常返回就视为 bash 可用（含 git）；文件操作优先用 read / write / edit / glob，
  glob 偶发失败时改用 read 读目录。
- 动手前读 `PROGRESS.md`（硬要求，见 §1），再按 §10 的文档路由读对应模块文档。

### 常用命令

一律用 `uv run`，不要直接调 `.venv/bin/python`。

| 命令 | 用途 |
|---|---|
| `uv run aris serve [--only/--skip/--dry-run]` | 一条命令起全套（PG 自启、迁移、embedding 预热、WebUI） |
| `uv run aris doctor` | 环境与依赖自检；出问题先跑它 |
| `uv run aris info` / `config` / `modules` | 路径、配置、模块开关等事实（只读；`config show` 脱敏） |
| `uv run aris tui` | TUI 调试对话（不自启数据库） |
| `uv run aris web` | 只起 WebUI |
| `uv run aris db init\|start\|stop\|status\|migrate\|psql` | 便携库管理；`psql` 直接进库看数据 |
| `uv run aris knowledge add\|list\|remove\|search\|reindex` | 知识库摄入与检索 |
| `uv run aris llm list\|check\|test\|fetch\|missing` | 提供方与模型管理 / 缺失记录（只读） |
| `uv run aris store info\|embed` | embedding 自检 / 试算 |
| `uv run aris inference status\|hardware\|backends\|runtime\|load\|unload\|ps\|models` | 本地推理：后端 / 运行时 / 模型管理（探测类命令只读、不落盘） |
| `uv run aris backup create\|list\|restore\|delete\|verify` | 备份与恢复（tar.zst + manifest；恢复是整体覆盖，先停服务） |
| `uv run pytest [-q] [tests/test_x.py]` | 测试 |
| `bash scripts/check.sh` | 本地全检：ruff check / format + mypy + pytest（提交前跑） |
| `bash scripts/release.sh [--beta] <版本\|patch>` | 发版准备：切 `release/` 分支并 bump（只改文件，不推送） |

**CLI 功能必须 ≥ WebUI**：WebUI 有的能力，CLI 必须先有（只能多不能少）；新增 WebUI 功能前先补对应命令。
原因见 §6「前后端边界」：CLI 属于后端，前端只是壳。
通常情况下，能使用CLI也就意味着能使用终端工具，因此如改配置这类功能可以通过vim/nano/sed......实现，不需要在cli额外添加实现

## 3. 项目

Aris 是一个**基于大语言模型、类似 Neuro-sama 的赛博生命**。

- **交互以语音为主**（STT → LLM → TTS），文字为辅，并接入外部平台（Matrix / Discord 等）。
  TUI（`aris tui`）只是开发调试入口，WebUI 是运维管理后台，两者都不是最终对话界面。
- **单进程多会话**，每个角色一个当前会话；记忆与历史按角色（`cid`）分区。
- **多人格 = 多个人**：各自会话、各自记忆，互相是不同的人；**不做人格分裂**。
- **跑起来**：`uv sync` → `uv run aris serve`。首次启动会播种 `<data>/config/`、自动获取便携
  PostgreSQL（需联网数分钟），WebUI 在 `http://127.0.0.1:9690`。
- 纯个人项目，但**可维护性是最高优先级**，目标运行数年。
- **许可证**：AGPL-3.0-or-later，全文见 `COPYING`；打包元数据以此为准。
- **开发节奏**：先跑通核心链路（STT → LLM → TTS），再逐层叠加能力；基础架构方向提前定，
  功能随后逐步完善。

## 4. 目录地图

| 路径 | 职责 |
|---|---|
| `src/aris/infra/` | 项目基础设施：`paths` 数据目录 / `settings` 启动配置 / `toml` 模块配置 / `profile` 配置档 / `config_items` 配置项元数据 / `modules` 模块开关 / `logging` / `branding`；不 import 业务模块 |
| `src/aris/core/` | 总线内核（`core/bus/`：服务原语 + 事件 + 审计）、LLM 提供方抽象（fallback / 流式 / 工具调用） |
| `src/aris/service/` | 服务与事件契约声明树（`@service`/`@event` + 类型），路径由模块路径 + 函数名自动派生；新增服务只动这里与归属模块 `register()` |
| `src/aris/store/` | 存储基础设施：便携 PG + pgvector、连接池、迁移机制、向量检索 helper、embedding 门面（转调 `inference`，本模块不算向量）；不认识业务语义 |
| `src/aris/inference/` | 本地模型推理（不只为 embedding）：模型目录与下载、后端 / 运行时安装（独立 worker 环境）、加载调度；向量与文本计算都在这里，不进主进程 |
| `src/aris/knowledge/` | 知识库：外部资料的 RAG（摄入 / 分块 / 检索）；向量经总线取自 `inference`（维度随模型，不定死）；不做 skill，只经总线暴露；摄入走 CLI，agent 只给检索工具 |
| `src/aris/behavior/mcp/` | 归属 behavior 的通用 MCP 客户端：官方 `mcp` SDK + `<data>/config/mcp.toml` 驱动 transport；owner 线程 asyncio，同步服务（见 `docs/forAiDoc/MCP.md`） |
| `src/aris/memory/` | Aris 的个人记忆（对外名 **AMS**，代码仍叫 memory）：事件抽取、事实与人物卡、两周记、大会话时间轴、注入四块；full（PG + pgvector）/ lite（SQLite）双后端；详见 `docs/forAiDoc/MEMORY.md` |
| `src/aris/character/` | 角色载体：`<data>/characters/<cid>/`（`prompt.md` 人设 + `character.toml` + `notes.sqlite` 角色笔记）；`cid` 创建时可手填、留空自动生成（12 位十六进制），**创建后不可改**；改名 / 改人设不影响 |
| `src/aris/behavior/` | 行为：工具注册表（含世代同步）、agent loop、内置工具、skills 系统；联网搜索是**引擎池**（`behavior/search/`：Bing 直连 / Tavily 含 keyless / Exa 经 mcp，见 `docs/forAiDoc/WEB-SEARCH.md`） |
| `src/aris/chat/` | 文字对话：会话状态机、入站队列与攒批、agent 轮次执行、历史落库；TUI（`aris tui`，开发调试用） |
| `src/aris/platforms/` | 消息平台接入：入站管线（去重 / 门控 / 段头）、出站管理与别名簿、平台适配器（`adapters/matrix/`） |
| `src/aris/backup/` | 备份与恢复（tar.zst + manifest，带版本与校验、可回滚） |
| `src/aris/cli/` | CLI 组装根 / 入口（**独立顶层包，不放 `core/`、不做可开关 CMCB 模块**）：`parser.py` + `main.py` + `commands/*`；`aris.cli:main` |
| `src/aris/serve/` | 启动编排：唯一组装根，按序拉起各模块；单向、非守护、不含 TUI（约束见 §6「CMCB」） |
| `src/aris/config_registry.py` | 配置事实入口：按固定清单 import 各模块的配置声明（触发 `@config_file` 登记）并提供 `config.items`；只 import，不跑启动步骤、不连库 |
| `src/aris/webui/` | 管理后台（Jinja SSR + Alpine.js）：鉴权 / 仪表盘 / 审计 / 连接与提供商 / 技能 / MCP / 配置 / 日志 / 知识库 / 记忆 / 历史 / 角色 / 备份 / 消息平台 / 本地模型 |
| `src/aris/i18n/` + `src/aris/locales/` | 文案本地化：`t()` 取 `locales/<语言>/<域>.json`，`zh-CN` 兜底；新增用户可见文案走这里，不硬编码 |
| `src/aris/voice/` | STT / TTS：占位（v1.0 不做）；TTS 已定 Edge TTS 起步（Azure 备选），STT 选型未定 |
| `src/aris/autorun/` | 定时与主动任务（规划中，目录尚未创建） |
| `src/aris/seed/config/` | 随包配置模板：首次启动幂等播种到 `<data>/config/`（只补缺失，不覆盖用户改动） |
| `webui/`（仓库根） | WebUI 前端工具链（UnoCSS + Alpine.js，pnpm）：只产出 `src/aris/webui/static/app.css`；产物入库，不装 Node 也能跑 |
| `<data>/` | 运行时数据（不进 git）：**必须带** `config/`（含密钥）`pgdata/` `knowledge/` `characters/` `skills/` `autorun/`；其余运行期生成（`state/` `logs/` `memory/` `chat/` `backups/` 与可重建的 `models/` `runtime/` `pg/` `bin/`），分层清单见 `infra/paths.py` |
| `docs/forAiDoc/` | 设计与契约文档（为什么这么设计、接口是什么） |
| `docs/dev-flow.md` | 人类开发流程（分支 → 提交 → 合并 → 发版） |
| `tests/` | pytest 用例与测试支持（`tests/support/` 提供 mock LLM / HTTP）；`tests/live/` 放需真模型的用例，默认不跑 |
| `scripts/` | 本地检修与发版脚本（`check.sh` / `release-check.sh` / `release.sh` / `bump-version.sh` / `install-git-hooks.sh`） |
| `changelogs/` | 历史版本变更记录归档（最新版本在根 `CHANGELOG.md`） |
| `CHANGELOG.md` | 最新版本与未发布改动（`[Unreleased]` 置顶） |

## 5. 编码规范

- **语言**：变量 / 函数 / 类名一律英文；注释与 docstring 一律中文。
- **Python**：最低 3.15（`requires-python = ">=3.15"`，CI 同版本），尽量用新特性；包名 `aris`，src 布局，依赖用 uv 管理。
- **类型标注**尽量全，公开函数 / 类必须完整。
- **行宽**：**代码**限 100 列；**文档不限宽**。
- **格式与静态检查**：`ruff format` + `ruff check`（行宽 100，规则见 `pyproject.toml`）；
  `mypy` 随 S10.5 扩到全仓 `src/aris`（见 `docs/process/v1/S10.5-mmcb.md`）。
- **行尾 / 缩进**：由 `.editorconfig`、`.gitattributes` 统一（LF、UTF-8）。
- **C 代码**：clang-format（仓库根 `.clang-format`，行宽 100）。命名：函数大驼峰（`ArisDemoAdd`）、
  变量小驼峰（`userCount`）、指针星号靠变量（`int *p`）、常量宏 UPPER_SNAKE_CASE。
  `src/aris/csrc/` 保留为 C 扩展示范（demo），真实性能热点再按需加入，**不要删**。
- **注释**：简单代码不写废话；复杂算法、业务逻辑、易误解处写清楚。
- **KISS**：一个东西只做一件事，每处职责单一；不写聪明的花活。
- **YAGNI**：不为不存在的需求设计，但基础架构方向要提前明确。
- **轮子哲学**：小功能自己写；重活（数据库、语音、LLM SDK）用成熟库。
- **重构态度**：核心 / 基础模块尽早重构；外围模块记账延后。能跑就不动，除非它开始阻碍开发或影响正确性。
- **技术栈（已定，勿自行更改）**：Python 为主、C 辅助（性能敏感处）、必要时 TypeScript；
  pydantic-settings 配配置；loguru 记日志；pytest 写测试；ruff + mypy 做静态检查。
- **加依赖**：用 `uv add`；主进程依赖保持轻量，推理 / 模型类重依赖不进 `[project.dependencies]`，
  由 `inference` 的 worker 环境按需安装；默认依赖组只有 `dev`，`uv sync --no-default-groups` 即轻量环境。
  锁什么 / 不锁什么见 `docs/forAiDoc/DEPENDENCIES.md`。
- **对外文案**：项目显示名与仓库地址只在 `src/aris/infra/branding.py` 定义（模板经渲染上下文取
  `app_name` / `github_url`），新增用户可见文案同样收成常量。**生态名与产品名刻意区分**：
  GitHub 组织 `aris-project-ai` 代表生态，产品名为 `Aris Lyra`，组织不随产品改名。
  **代码标识不随品牌改名**：`import aris`、命令 `aris`、`ARIS_` 前缀、数据目录名保持稳定。

## 6. 架构约束

### CMCB（跨模块通讯总线）

- **定位**：`src/aris/core/bus.py` 一处承载三件事——服务注册表、事件广播、审计。
  全项目的模块间通讯都走它，模块之间不互相 import。
- **作用之一是在项目内替代 HTTP**：内部协作优先走总线（或既有机制），不要为项目内部通讯新增 HTTP 接口。
- **服务面**：`provide(name, fn)` 注册、`call(name, ...)` 调用（同步、可有返回值）、
  `has_service(name)` 探测、`services()` 列出。服务名 `domain.verb`、事件名 `domain.event`，2~3 段
  （如 `llm.providers.load`、`store.vector.search`）；前缀是**功能域**——多数等于顶层模块名，
  少数用 `core` / `behavior` 下的子能力名（`llm` / `audit` / `http` / `loop` / `tools` / `skills`）；
  代码标识符不带 `aris`。
- **注册方式**：核心类在自己的 `__init__` 里 `provide` 自己的方法（实例自注册）；
  可关模块把模块级 `provide()` 与迁移登记收进模块级 `register()`，由 `serve.assemble()`
  按模块开关显式调用，`__init__.py` 只做定义 / re-export（不 `provide()`、不 import 迁移）；
  `core` 是常驻基础设施，保持 import 即注册。不另建注册中心。
- **缺失与异常（三态，2026-11-11 定）**：`call` 遇到未注册的服务时，按**归属模块的实际装配状态**分级：
  - 归属模块**本次没装配**（开关关 / `--skip` / `--only`）→ 记 **debug**、**返回 `None`**（预期降级）；
  - 归属模块**已装配**、或前缀属于 core 常驻域（`llm` / `audit` / `http`）、
    或前缀根本不存在（拼错）→ **抛 `ServiceMissing`**（带服务名、归属模块与模糊建议）；
  - 被调函数抛异常 → 审计记 `ok=False` 后**原样抛出**。
  归属靠 `infra/modules.py` 的 `ModuleSpec.services` 前缀反查，**装配集由 `serve.assemble()` 注入**
  （取 `resolve_modules()` 的实际结果，不读 `modules.toml`）；没跑过 `assemble()` 的脚本保守保持
  「miss 返回 `None`」。因此调用方只在模块可能没装的地方判 `None`，不要为「装配 bug」写兜底；
  必需路径直接 `with call("store.connect") as conn:`——模块开着却缺服务就该当场炸。
  **不设 `call_required()` 之类的双方法**：可选性边界由模块开关决定，不由调用点各自声明。
- **事件**：`emit(event, payload)` / `subscribe(event, handler)`，同步执行；
  无订阅者时静默丢弃，单个订阅者异常不影响其他订阅者。
  **现状**：发布者有 `chat.turn_finished`（轮末维护窗口）、`system.freeze` / `system.thaw`（备份前后）、
  `mcp.tools_changed`、`audit.event`；总线订阅者只有 memory（听 `chat.turn_finished`）；
  WebUI 的 SSE 走自有 broker，不经总线事件。事件面是点到点使用，别把它当通用能力铺开。
- **审计**：每次 `call` / `emit` 记一条流水（`audit.recent` / `audit.summary` 本身也是总线服务），
  审计失败不影响业务调用。
- **不走总线的边界**：对象构造 / 依赖注入、同模块内部调用、纯类型引用（如 `Message`）、CLI 组装根。
- **serve 是启动器，不是库**：任何模块不得 import `serve`（`cli` 入口与测试除外）；运行期单例（engine / registry / runtime）归 `behavior/runtime.py`。
- **import 边界有守门**：`tests/test_import_boundaries.py`（AST 扫绝对 + 相对 import）禁止**跨业务模块直接 import**，
  放行 `core` / `infra` / `service` / 组装根 `cli` / `serve` / `config_registry` / **迁移登记** / **运行时依赖注入**（`chat → behavior`）；
  同一文件还把每条相对导入**真实解析**一遍（见 §11）。
  `scripts/check.sh` 的 `pytest` 已包含。
- **依赖声明与核验**：各模块声明自己的 `REQUIRED_SERVICES`，由 `serve` 的 `services` 步骤
  （required）统一核验；`serve.assemble()` 是**唯一**的 import 触发点，别在别处 import 所有者模块。
- **改服务时**：新增 / 改名 / 删除要全仓搜索调用点；**清单以 `aris services list` 为准**，
  文档里不再维护服务表（必然漂移）。
- 命名规则、注册方式与边界详见 `docs/forAiDoc/CMCB.md`。

### 模块自治与部分启动

- **每个模块都能单独运行，即使功能残缺**：`serve` 只负责按序拉起与收尾，不替模块做失败级联；
  外部资源不可用时模块自己降级并记日志（`degraded`），不因为「依赖没起来」就拒绝装配。
- **模块关闭 ≠ 资源不可用**：`modules.toml` 关掉的模块不装配，依赖方级联关闭（`skipped`）；
  已装配但 PG / 平台 / 模型不可用 → 各自残缺运行，不级联。
- `needs` 只决定启动顺序与 `--only` 闭包；档位只有 `fatal` / `required` / `optional` 三档，
  收尾顺序与退出码见 `docs/forAiDoc/SERVE.md` §5。
- 同一 `<data>` 只有一个主写者，由 `<data>/state/instance.lock` 的内核排他文件锁保证；
  不写 pid、不删锁文件，进程退出（含 `SIGKILL`）自动释放，不依赖 PG 可用。详见 `docs/forAiDoc/SERVE.md`。

### 前后端边界

- **本体内置前端只有 WebUI**；桌面 / 手机客户端属于外部客户端，不属本体，只通过后端公开地址接入。
- **CLI 属于后端**：与 `serve` 同侧，直接读 `<data>/`、直接调模块。因此「CLI 能力 ≥ 前端」是架构上的
  必然，不是口号——前端是壳，任何前端能力都必须先在后端 / CLI 存在。
- 日常操作以 WebUI 为主，CLI 用于诊断、脚本化与出问题时的救援；不要求普通用户会 CLI。
- 前端不承载业务逻辑：路由只经 `core.call`；路径一律由 `infra/paths.py` 解析（有守卫测试兜底）。

### 依赖与错误处理

- 依赖方向单向：`memory` / `knowledge` → 总线 → `store`，不许反向依赖。
- 核心逻辑快速失败、不留脏状态；外围功能宽容降级，但**降级必须记日志**，禁止静默失败。
- **必填配置缺失或非法 = 进入错误处理**（该功能不可用 + error 日志），不静默取默认值；
  只有可选项缺省才用默认值。
- **适配层必须隔离**：插件 / 兼容层（如 AstrBot 适配）原子化，上游变动不得倒逼本体大改。
- **模型的属性不是项目常量**：维度、上下文长度、能力开关这类值一律从模型元信息读，
  **不写死、不设「兜底默认值」**——拿不到就报错（带可操作提示），因为猜错的结果（建错表宽、
  发错请求）往往要到很久以后才暴露。静态检查防不住这条（确有其合法的模型适配写法），
  靠**行为测试**守：喂不同参数，断言输出跟着变。

### 单一会话

- Aris 只有一个当前会话（**每角色一个**）；**不做、也不允许子代理**；
  一切输入无论来自 TUI、语音还是 SNS，都进入同一个会话。
- 会话复用最近一段（**冷却默认 1 天**，可配、最大 5 天；2026-11-07 定。复用同一会话能吃到 prompt cache，直接省钱）。
- 并发输入**串行排队**，不并行改历史。
- compact 摘要、记忆提取这类**同一会话的内部维护动作**不算子代理。

### 配置

配置只有一处：`<data>/config/`（路径由 `src/aris/infra/paths.py` 决定）。缺失时回落到随包种子模板
`src/aris/seed/config/`——首次启动幂等播种（只补缺失、不覆盖用户改动；secrets 置 0600）。

| 文件 | 管什么 | 读取方式 |
|---|---|---|
| `<data>/config/settings.toml` | 启动级参数（`[settings]` 表，非密钥） | 键映射成 `ARIS_<KEY>`，再由 pydantic-settings 读（`src/aris/infra/settings.py`） |
| `<data>/config/secrets.toml` | 密钥：按用途分组（`[llm.deepseek] api_key`、`[platform.main] access_token`、`[webui] password_hash`） | `secret()` / `has_secret()`（`src/aris/infra/settings.py`）；`--secrets-overlay` 可临时叠加 |
| `<data>/config/providers.toml` | LLM 提供方：base_url、api_format、超时、模型 | `src/aris/core/llm/config.py`；`ARIS_LLM_PROVIDERS_FILE` 可覆盖路径 |
| `<data>/config/<module>.toml` | 各模块可调参数（清单看 `aris config list`；随档 / 全局分流见 `docs/forAiDoc/CONFIG.md`） | `src/aris/infra/toml.py`；配置项元数据在 `src/aris/infra/config_items.py` |
| `<data>/config/modules.toml` | 模块开关（`[modules]`） | `aris modules` / serve 装配 |

- 优先级：代码内 dataclass 默认值 < 种子模板 < `<data>/config/*.toml` < 进程环境变量。
  缺文件、缺键、解析失败按默认值兜底并记 warning，不抛异常；但**必填项为空或非法不兜底**，
  按上面的「依赖与错误处理」处理。
- `data_dir` 不写进 TOML：只认进程环境变量 `ARIS_DATA_DIR`（否则鸡生蛋）。
- 收口原则：枚举 = 代码内 StrEnum；实现细节 = 模块顶部常量；真正可调的才进 toml；
  密钥永远只在 `<data>/config/secrets.toml`（其他 toml 不写密钥，也不写环境变量名）。
- **可调项直接给扁平键，不做「预设 / 档位」包装**（2026-11-11 定）：配额、阈值、窗口这类行为参数
  一律以独立 TOML 键表达，不额外造「轻 / 标准 / 深」预设层——预设等于多一份要同步的真相。
  人格与表达归角色提示词（`prompt.md`），不做结构化风格开关。
- 不再有 `.env`：配置一律 TOML；临时覆盖用进程环境变量。
- 详见 `docs/forAiDoc/CONFIG.md`。

### 可迁移性与启动幂等

换机 = 新机 `git clone` → **用备份恢复**（`aris backup restore`，见 §4 `backup`）→ `uv run aris serve`。
手工拷 `<data>/` 也能起（分层约束相同），但**正式路径是备份**：manifest 带版本与校验、
失败可回滚、能判定跨版本兼容；裸拷贝做不到这些。

- 不写死绝对路径；**不把「已验证状态」存进库**，一切启动时重新探测。
- 启动必须幂等：缺什么补什么，重复执行无副作用。
- 端口与角色名**不写进配置文件**（端口运行期分配，角色名新建集群统一 `aris`）。
- `<data>/` 分层：**必须带** `config/` `pgdata/` `knowledge/` `characters/` `skills/` `autorun/`；
  **可重建** `pg/` `bin/` `models/` `logs/` `state/` `runtime/`；`.venv/` 不在 `<data>/`。

### 数据与密钥

- 运行时数据（配置、密钥、日志、数据库文件）统一放 `<data>/`，**不进 git**。
- `<data>/pgdata/` 是全部业务数据（记忆、知识库都在库里），**不要手删**；要重置先问开发者。
- 密钥（API key）一律放 `<data>/config/secrets.toml`（0600，播种时自动设置），**不进 git**；
  进程环境变量优先，可临时覆盖。
- 日志：`<data>/logs/YYYY-MM-DD/aris.log`；级别 `ARIS_LOG_LEVEL`，轮转与保留见 `<data>/config/logging.toml`。
- **备份对象只有 `<data>/`**：运行期可变数据一律在 `<data>/`，`<data>/` 之外不放需要备份的东西；
  备份 = 打包 `<data>/` + 元信息（版本、备注等）；数据库在跑时用 `pg_dump` 或先停库更稳。

### 常见改动落在哪

| 要加 / 改 | 动哪里 |
|---|---|
| 新的跨模块能力 | 在模块 `register()` 里 `provide` 服务（清单用 `aris services list` 查，文档不再列服务表） |
| 新的内置工具 | `behavior/tools/<name>.py`（提供 `register(registry)`）+ 在 `tools/__init__.py` 汇总注册 |
| 业务模块的 agent 工具 | 壳声明在**能力归属模块**：模块内 `tools.py` 构造 `ToolSpec`（`core/tools.py`），`register()` 里 `provide("<模块>.ai_tools", tool_specs)`；behavior 装配时探询收编，behavior / serve 零改动。工具 fn 不 provide 成总线服务。`ToolSpec` 除 `name/description/parameters/fn/owner/needs_context/enabled` 外**契约已定加** `concurrency_safe`（可选，不写不可并行）/ `read_only` / `timeout_s` / `max_result_chars`（均已落地）；统一 `ToolResult`；默认串行 + 并行实验性 `tool_call_concurrency`；**eager** `chat.toml eager`（`wait|native|auto|manual`，默认 `native`）；不加确认/破坏性/幂等/任务/排他；契约 §3.9。**文案不做人味**（不拟人、无第一人称）：只有 HTTP 报错给映射成「限流 / 鉴权失败」等人话 |
| 新的数据库表 | owner 模块自己的 `migrations.py`（`register([Migration(...)])`）：owner 内 version 递增，历史迁移不许改写；备份的库版本常量由守卫测试对照全部 owner，漏改会红 |
| 新的可调参数 | 模块配置 dataclass 加字段（`Annotated` 元数据）+ `<data>/config/<module>.toml`（模板进 `src/aris/seed/config/`）；新配置类在 `src/aris/config_registry.py` 登记（随档 / 全局）；密钥不进来 |
| 新的 CLI 子命令 | `cli/commands/<域>.py` 的 subparsers（含 `-h` 文案；`--version` / `--help` 在 `cli/parser.py`）；用户可见文案进 `locales/` |
| 新的模块 | `infra/modules.py` 登记 `ModuleSpec`（开关 / 服务前缀 / `needs`）+ `serve/__init__.py` 的 `assemble()` 加 import + `serve/steps.py` 加步骤 + 声明 `REQUIRED_SERVICES` |
| WebUI 页面 | `webui/routes/` + `webui/templates/` + `webui/static/`；路由一律走 `core.call` |

## 7. 验证

- 改动可能影响运行时，**必须实际运行验证**。
- **提交前**跑 `bash scripts/check.sh`（ruff check / format + mypy + pytest）；涉及业务逻辑的改动
  至少跑它，确认无回归。
- 纯文档改动不需要跑测试。
- **开发闭环**：改代码 → 跑测试 / 起服务实测 → 更新文档（契约变化写模块文档，状态变化写
  `PROGRESS.md`）→ 提交。
- **测试细节**：用例在 `tests/`；`tests/support/` 提供 mock LLM / mock HTTP；
  `tests/conftest.py` 会调用 `serve.assemble()` 注册全部服务。依赖真库的用例（marker `pg`）在 PG 未运行时自动 skip，
  跑全量前先 `aris db start`；依赖 embedding 的用例（marker `embedding`）只在**没配置**时 skip
  （模块关闭 / 运行时未装 / 模型未下载）——配置了却算不出向量直接失败，不静默跳过；
  集成档用 `ARIS_REQUIRE_PG=1` / `ARIS_REQUIRE_EMBEDDING=1` 要求「缺了就失败」。
  单跑一个文件：`uv run pytest tests/test_xxx.py -q`。

## 8. Git 流程

- **`develop` 是日常汇聚分支**：所有开发先开 feature 分支（`feat/` `fix/` `docs/` `refactor/` 前缀，
  从最新 develop 拉出），分支内小步提交，验证后 `git merge --no-ff` 合并回 develop，
  随后删除本地与远程 feature 分支（远程操作由开发者执行）。日常开发不直接碰 main。
- **`main` 只进发布**：正式版从 `release/vX.Y.Z`、beta 从 `release/beta-vX.Y.Z` 向上游 `main`
  开 PR（`--no-ff` 合并）并打 tag，合并后 `main` 再回合并 `develop`；发版 PR 用原生 auto-merge
  （检查全绿自动合并）。**`develop` 不得直接合并进 `main`**（不发版的合并一律不做，v1.0.0 特批也不含这一条）。
  **合并后同步回 fork**：`git fetch upstream && git switch develop && git pull upstream develop && git push origin develop`。
  完整流程与自查见 `docs/dev-flow.md` §6。
- `oldWish` 已迁出主仓库（独立仓库在 `tmp/oldWish`，带完整历史）；主仓库不再保留该分支。
- **提交信息**：`<type>(<scope>): 简短中文描述`，type 取
  `feat|fix|docs|refactor|chore|test|build|ci|perf|style|revert`。
- **body**：空行后**用 `-` 分条**列出改了什么，每条一两句，必要时简述原因；
  不要写成技术文档长文（踩坑与背景记进本文件陷阱节或 `PROGRESS.md`）。
- **footer**：可选，body 后空一行写 `Refs: #123` / `Closes #123` /
  `BREAKING CHANGE: ...` / `Co-authored-by: ...`；没有可关联内容不写，不硬凑。
- **一次提交只做一件事**（代码与文档分开）；同一文件的改动一次改完。
- **Fork + PR 模式**：上游 `aris-project-ai/Aris-Lyra`，日常推到 fork
  `kasamorin/Aris-Lyra` 的 `develop`；攒够后向上游 `develop` 提 PR，不直接推上游。**但 v1.0.0 开发期间特批（见下）：直推不用 PR，也可两个仓库都推；非要 PR 也可以**（已配 `gh`，AI 可自行提交 PR + 自行通过）。
- **推送由开发者执行**：默认 AI 只做本地提交，**不执行 `git push`**；需要推送时提醒开发者，由其本人推送。**v1.0.0 开发期间特批**：AI 可 `git push`。
- **发版由开发者决定**：bump / tag / GitHub Release / 合并 main 等发版动作，AI 必须先征得开发者明确同意，
  不得私自执行发版流程。**v1.0.0 开发期间特批**：AI 可发版。
- **v1.0.0 开发期间特批（2026-11-28）**：**允许 AI 进行 `git push` 和发版**（推 `origin` fork + `upstream` 上游，**两个仓库都可**；
  **直推不需要 PR**；非要 PR 也可用 `gh` 提交 + 自行通过；`gh` 已配）。**直接 `git push` 失败则不 push 并提醒开发者。**
  **`v1.0.0` 正式版本发布前必须停下来告诉开发者**；**`v1.0.0` 发版操作本身需要使用 PR**（`release/v1.0.0 → main` + tag + main→develop + 合并回 fork + 同步）。
  范围：**仅 v1.0.0 开发期间**，到 v1.0.0 发布为止；**v1.0.0 正式发布那一刻停**。
- **不绕过推送限制**：不得用改动 ssh 配置、替换 remote、伪造 token 等手段绕过 push / 分支保护；**不 `git push --force` / 不强推**；
  **不直接推 `main` 绕过 `release/vX.Y.Z` + PR**；遇到推送受限就停下来告诉开发者；
  **不删除 / 不覆盖不认识的改动。**
- 版本号攒到**阶段性发布**再 bump，不要为了「有进展」频繁 bump；**每个功能只做一遍**（见 `docs/process/v1.0.0-plan.md` §5.2.1 防返工）。
- **「跨越」横跨多个小版本 + AI 发版**：**v1.0.0 开发期间 AI 自主发版（特批），不要求每个小版本都由开发者指挥。**
  - **按 `Sx` 发**：一个 `Sx` 完成并验收后打对应 alpha tag（映射见 `docs/process/v1.0.0-plan.md` §9.2）；`Sx` 内小步提交不单独发版；**不发半成品**。
    **`S10` 记忆是紧密整体，不拆子功能发版**；**`S14` = `v1.0.0`**，正式发布前停。跑 `scripts/check.sh` + 实跑 serve + `scripts/release-check.sh` 后 bump；
    **默认 `alpha` on `develop`**；**不保留 `beta-v1.0.0`**。
  - **哪些功能在哪个版本发**：以 **`docs/process/v1.0.0-plan.md` §5 S1–S14 + §9.2 + `todolist.md`** 为准；**已定进 v1.0.0 的批次按 §5 顺序落到 v1.0.0**；
    **不阻塞主线的进 `v1.x`**；**v1.0.0「跨越」= 全量待办一次做完**；**v1.0.0 正式版本发布前停下告诉开发者**。
  - **AI 开发形态**：**每个 `Sx` 完成且验收：`scripts/check.sh` 全绿 + 实跑 `serve` + 更新契约 / `PROGRESS` + 提交 +（v1.0.0 特批）推送 + 打对应 alpha tag**；
    **`Sx` 内 task 不单独发版、不每个功能打断你、不做残缺版、不另开第二遍**。
- 仓库自带 commit-msg 与 pre-commit hook（提交格式 + 分支保护 + staged Python 的 ruff 检查），
  换机后先跑 `bash scripts/install-git-hooks.sh`。
- 纯格式化提交记录在 `.git-blame-ignore-revs`；首次 clone 建议
  `git config blame.ignoreRevsFile .git-blame-ignore-revs`。

## 9. 版本号

- **唯一源**：`src/aris/__init__.py` 的 `__version__`。`pyproject.toml` 走 `dynamic = ["version"]`，
  `uv.lock` 不记录本项目版本；`[tool.uv] cache-keys` 必须含该文件（否则改了版本 uv 不重建元数据）。
- **版本串只写数字**：`X.Y.Z` 或 `X.Y.Z.W`，不带 `.dev0` / `-beta` 等后缀；渠道只由 tag 表达。
- 当前三类渠道：beta / 正式版发布在 main，**alpha 只在 develop**：

| 渠道 | tag | `__version__` | 发版分支 → 发布位置 |
|---|---|---|---|
| beta（候选版，正式前验证） | `beta-vX.Y.Z` | `X.Y.Z` | `release/beta-vX.Y.Z` → main |
| 正式版 | `vX.Y.Z` | `X.Y.Z` | `release/vX.Y.Z` → main |
| alpha（开发通道，长期存在） | `alpha-vX.Y.Z` | `X.Y.Z` | 直接在 develop 打 tag |

- **渠道在 PR 阶段由分支名表达**（`release/beta-` 前缀 = beta，其余 `release/` = 正式版），
  CI 据此选测试档位（`check` / `integration` / `smoke`），见 `docs/dev-flow.md` §6。
- **号码全线唯一**：beta / 正式 / alpha 共用一条数字线，同一个 `X.Y.Z` 只能出现一次；
  有 `beta-v1.0.1` 就没有 `v1.0.1`，反之亦然；要发另一个渠道就用更高的号。
- beta 是正式版前的候选版（不是「小版本更新」标记）；渠道由 tag 前缀表达，不靠版本串排序。
- **密集发布、单个 patch 装不下的小功能**可下探一段：`vX.Y.Z.W`（beta 线写 `beta-vX.Y.Z.W`）。
- **alpha 渠道**：长期存在的开发通道（不限于 v1.0 前），只在 `develop` 发布；可跳过完整测试流程，
  但至少跑 smoke（含 `aris serve --dry-run` 启动检查），**不跑 PG / embedding 集成测试**；仍**占用数字线**。
- **beta 渠道**：正式版前的候选版，走 `release/vX.Y.Z → main` 标准流程；测试**含 PG + embedding**；仍**占用数字线**。
- **正式版**：跑完整流程（含 PG + embedding + 打包 + Release）；**占用数字线**。
- **v1.0.0 的定位**：定位上独自开发的最后一个版本，也是标准化流程定下来的第一个版本；
  **CD 必须在 v1.0 期间完成**，之后所有版本走同一套标准化流程，不再对流程做大变动。
- **大版本代号**：**v1 整个开发周期（v0.4.6 起、v2.0 之前）= 「跨越」（Cross）**，v1.0.0 是这条线的首个版本，
  **v1.0.0 本身就叫「跨越」，不再另起中版本代号**（2026-11-17 定）。
- **中版本代号**：从 **v1.1** 起，每个中版本（v1.1 / v1.2 …）各起一个代号，**在该版本开发周期开始时再定**，
  不提前预留名单（2026-11-17 定）；代号只写在本节与发版说明里，不散落到文档各处。
- 改版本用 `bash scripts/bump-version.sh <版本|patch|minor|major>`（发版推荐 `bash scripts/release.sh`，
  它会切 `release/` 分支再 bump）：校验干净工作区（`develop` 或 `release/*`）、
  号码未被占用、版本递增，改源 + `uv lock` + `uv sync`，**只改文件不提交、不推送**。
- **变更记录**：最新版本与未发布改动写在根 `CHANGELOG.md`（`[Unreleased]` 置顶，格式见该文件开头）；
  更早版本归档到 `changelogs/<版本>.md`。封版用 `bash scripts/bump-version.sh`（内部调
  `scripts/changelog.py` 自动归档上一版并切段），不要手工搬移。tag / release 描述取自 `CHANGELOG.md`
  的对应版本段，**没有变更记录不得发版**（`release-check.sh` 会检查对应版本段存在）。
- 发版前必跑 `bash scripts/release-check.sh`：号码已被任一渠道占用就 FAIL。
- **CHANGELOG 生成后人工润色**是固定一步：面向使用者归 section、删内部重构、写「升级注意 / Migration / BREAKING CHANGE」；
  改完重跑 `bash scripts/release-check.sh` 必须 PASS。
- **v1.0.0 changelog 范围 `v0.4.5.1...v1.0.0`**：**`[Unreleased]` 切成 `## [1.0.0]`，含从 `v0.4.5.1` 到 `v1.0.0` 的全部变化（巨量 changelog）**；
  之前 `0.4.x` 照常 `changelogs/<版本>.md` 归档；**v1.0.0 本身是 PR 发版**（`release/v1.0.0 → main`）；**正式发布前停下告诉开发者**。
- 历史 tag（如 `v0.4.2-beta`）保留不动；新规则从下一次 bump 起生效。

## 10. 文档路由

| 要做的事 | 先读 |
|---|---|
| LLM 接入 / `core` 模块 | `docs/process/v1/S7-llm-connection.md` + `docs/forAiDoc/LLM-PROVIDER-MGMT.md` + `docs/forAiDoc/CMCB.md` |
| 跨模块通讯总线 | 当前实现见 `docs/forAiDoc/CMCB.md`；S10.5 迁移后的目标契约见 `docs/forAiDoc/MMCB.md` |
| 配置体系 | `docs/forAiDoc/CONFIG.md` |
| 启动编排 `serve/` | `docs/forAiDoc/SERVE.md` |
| 记忆系统（AMS） | `docs/forAiDoc/MEMORY.md` + `docs/process/v1.0.0-plan.md` §4.7 + `docs/process/v1/S10-memory-character.md`；**AI 改 `MEMORY.md` 需开发者批准** |
| **决策模型（门控）** | `docs/process/v1.0.0-plan.md` §4.12——**决策模型不是 LLM，是单独一类（`decision provider`），不是对话模型/主模型，不是小模型兜底，不是 `openai_chat`/`openai_responses`/`anthropic_messages`，不是 `llm_error_mode`，不是 `thinking`，不是 `openai_live`/`full_duplex`**；**与 LLM 提供商同一套基础设施但独立类型**；输出概率分布而非文本、**不生成文本、不调工具、不流式、不 fallback 到 LLM、不与 chat fallback 混**；`/v1/systemone`（TypeSafe / HF Transformers / llama.cpp decision GGUF）与 OpenAI Decisions 两套协议；**`api_format systemone/openai_decisions/local` + `decision.model` `provider/model`；不是 `default_model`；不是 `fallback_models`；不参与 `memory`/`chat`**；**本地决策模型 = Aris 托管、暂不推荐具体模型**；任何功能不得以「存在决策模型」为前提。**动这块之前必须先读该节，不要把它当成小模型或聊天补全** |
| 知识库 | `docs/forAiDoc/KNOWLEDGE-BASE.md` |
| 通用 MCP 客户端 | `docs/forAiDoc/MCP.md` |
| 技能系统 | `docs/forAiDoc/SKILLS.md` |
| 提供商 / 模型管理 | `docs/forAiDoc/LLM-PROVIDER-MGMT.md` |
| WebUI 管理后台 | `docs/forAiDoc/WEBUI.md` |
| 可迁移性 / 单一会话 | `docs/forAiDoc/PORTABILITY-AND-SINGLE-SESSION.md` |
| **v1.0 施工总纲与验收（施工入口，v1 construction master）** | `docs/process/v1.0.0-plan.md` |
| **当前 `Sx` 施工文档（每批开工前必读）** | `docs/process/v1/Sx-<主题>.md`，S1–S14 均已开写，状态看各文档头部与 `PROGRESS.md`；**动模块前先读对应 `Sx`**。按主题找：基础 / S1，WebUI 外壳 / S2 + S5.5，备份 / S3，配置档 / S4，本地推理与连接池 / S5（S5a、S5b），会话与消息内容模型 / S6，LLM 连接 / S7，设置页 / S8，消息平台 / S9，记忆与角色 / S10，MMCB 迁移 + 全仓 mypy + 微信 ClawBot / S10.5，决策 · autorun + 知识库二期 + skills zip / S11，WebUI 大修 + WebChat 收口 / S12，打包 / S13，i18n 与公开 / S14 |
| 当前状态与下一步 | `PROGRESS.md` |
| 待办与阶段计划（唯一真相源） | `todolist.md` |
| 当前阶段施工文档（过程性） | `docs/process/`（阶段结束后移入 `docs/archive/`） |
| 项目蓝图 | `docs/forAiDoc/Aris-Lyra.md` |
| embedding（`store/` 门面侧） | `docs/forAiDoc/EMBEDDING.md` |
| **依赖版本管理（锁什么 / 不锁什么）** | `docs/forAiDoc/DEPENDENCIES.md` |
| **本地模型 / `inference` / 本地推理 / 本地 embedding** | `docs/process/v1/S5-local-inference.md` + `docs/process/v1/S5b-inference.md` + `docs/forAiDoc/EMBEDDING.md` + `docs/process/v1.0.0-plan.md` §4.6 / §4.29 + §3.8 组件清单；**`inference` 不是只为 embedding**；向量计算全在 `inference` 的 worker；推荐 `granite-embedding-97m-multilingual-r2`，不锁死单一模型、不定死维度（模型的属性不写死，见 §6） |
| **CLI 拆分** | `docs/process/v1.0.0-plan.md` §5.2 + §4/§6（`aris/cli/`）；**CLI 组装根，不做可开关模块** |

### 文档规范（`docs/forAiDoc/`）

**分层**：AGENTS 是规则与唯一索引；`docs/forAiDoc/` 只收**契约与约束**（边界、接口、为什么这么设计、坑、未决）；
`docs/` 放人类文档（如 `dev-flow.md`）；`docs/process/` 放阶段施工文档（过程性，阶段结束后移入 archive）；
`docs/archive/` 只读。**状态进 `PROGRESS.md`，待办进 `todolist.md`，过程进 archive。**

**彻底抛弃增量式文档**：文档只写**当前有效结论**，不写**增量 / 叠层**——**不按日期堆加 `2026-xx-xx 定` 叠层、
不留 `~~已定~~` / `~~删除~~` 划线、不留「原先…现在…」「已被取代」「此前…」历史对照、不写「本轮新增…上一版…」、
不写「先做了残缺版后来补」**。**改动直接改成最终状态，过期内容删掉或改成指针，历史去 `docs/archive/` / commit / `PROGRESS`，
不在当前文档里留痕。** `PROGRESS.md` 只写当前 + 在手；`todolist.md` 只写未做 + 已定指针；**同一事实只一处**。
**各文档对齐**：契约 / 状态 / 待办分层、术语一致、**契约已定 vs 代码未实现**分清。**不写行号 / 服务表 / 配置表 / 文件名清单。**
本规范只适用于AI， `docs/forAiDoc` 从目录名也可以看出只适用于AI，对于人，文档现阶段放在 `docs/` 根目录。
人类开发者不受本文档以及其他针对AI的文档的约束。对于人，规范将在后续完善。

- **人类文档不引用 AI 文档**：`AGENTS.md` / `CLAUDE.md` 由 harness 自动注入，人类文档
  （`README.md`、`docs/dev-flow.md` 等）只指向人类文档，不把读者引到 AI 规则。
- **v1 前文档目录保持平铺**：人类文档放 `docs/` 根，不建 `docs/user｜dev`；
  分语言（`docs/zh｜en`）等文档站时一起做。
- **术语**：后端事实叫「配置项」，前端称呼叫「设置」（设置是配置的前端）。

**准入（硬规则）**：

1. **能从代码或 CLI 得到的事实不写文档**——模块 / 开关看 `aris modules list`，服务看 `aris services list`，
   工具看 `aris tools list`，配置看 `aris config list|show`，路径与版本看 `aris info`，健康看 `aris doctor`。
   文档不再抄这些表与清单。
2. 历史、进度、待办、过程不进 forAiDoc。
3. 一个事实只写一处；其余只留指针。
4. **不写行号、文件名清单、函数名清单、服务表、配置项表**——这些必然漂移；引用符号名或命令。

**每份文档固定开头**：

```
# <主题>
> 状态：契约 | 暂停 | 搁置
> 代码入口：src/aris/<module>/
> 事实查看：aris <command>
```

- **每个 `Sx` 必须有「上游交代」一节**：别的批次记在它头上的账，要么**搬进来**、要么放一条明确指针。
  接手的批次从来不会主动去翻别人的文档——把「S10 须接手 X」写在 S6 里，等于没写。
  交付前自查：本批有没有收下别人交过来的东西、有没有把不做的说明理由。

**其它**：正文不写日期（外部资料快照在头部标抓取年月）；不设行数上限，但写长了先自查是否重复或该拆；
**未开工的设计不进 forAiDoc**（归档，开工时按 `todolist.md` 重写）。**`MEMORY.md` 也是 `docs/forAiDoc` 契约，但 AI 要改它必须先得到开发者明确批准。**

## 11. 已知陷阱

一句话一条，只写结论；来龙去脉见提交说明与 PR。

### 数据库 / 迁移

- 迁移「报成功但表不存在」：建跟踪表后必须先 `commit()`，再逐条跑迁移。
- **便携 PG 是项目本地的**：不注册系统服务、不随开机自启；用 WebUI / 对话前先 `aris serve`
  （或 `aris db start`）把它拉起来。
- `pg_isready` 退出码 `1` 也可能是「在跑但拒绝本次探测」，只有 `2` 才算停。
- 残留 `postmaster.pid` 与 run 目录里的 `.s.PGSQL.*`（含 `.lock`）都会挡住启动，两类一起清。
- **`.s.PGSQL.<port>` 文件残留 ≠ 实例在跑**：停库（含 `-m fast`）后 socket 文件常留着。
  任何「实例是否在跑」的快速判断都必须**真连一次 socket**（本地 socket 连不上的成本是微秒级），
  只看文件存在会误判，进而白等连接池 5 秒超时。
- `pg_ctl -o "-k <相对路径>"` 必失败（启动后会 chdir 到 PGDATA），一律传绝对路径。
- 不要 `pkill -f 'data/pgdata'`：模式会匹配到自己的 shell。
- 系统 PostgreSQL 未必装 pgvector；`CREATE EXTENSION vector` 会失败，用
  `ARIS_PG_SOURCE=project` 强制走 `<data>/pg` 便携实例（`ARIS_PG_BIN` 仍最高优先）。
- **`search_path` 是连接级状态，池化连接会泄漏给下一个借到的人**：`psycopg_pool` 的
  `_reset` 是可选回调，我们没传——`SET search_path` 设完会留在连接上。多租户 / 多 schema 场景
  **一律用 schema 限定的表名**（`"schema"."table"`），不要靠 `SET`。另外 PostgreSQL 官方文档
  把「把 schema 加进 search_path」列为信任边界问题（能建对象的用户可抢先建同名表）。
- **SQLite 与 psycopg 的接口差异必须逐项处理，不能共用一套写法**：DDL 类型（SQLite 不认
  `uuid` / `timestamptz` / `now()`，时间一律 ISO8601 TEXT 由应用层写）、游标
  （`with conn.cursor()` 在 sqlite3 上抛 `TypeError`）、事务（sqlite3 连接没有 `transaction()`）。
  **每写一处 DDL / 查询都要问一句「两边都成立吗」**。

### 依赖 / 打包

- 主进程不依赖 torch / onnxruntime 这类重依赖：推理包装进 `inference` 的 worker 环境（Python 3.13），
  没有 cp315 wheel 的包进不了主进程环境，别往 `[project.dependencies]` 里加。
- 缓存与 HOME 要收进 `<data>/`（`MAMBA_ROOT_PREFIX` / `CONDA_PKGS_DIRS` / `XDG_CACHE_HOME` / `HF_HOME`）。
- 只读 `~/.cache` 的环境给 uv 加 `UV_CACHE_DIR=$PWD/data/.uv-cache`。
- KDE Baloo 默认索引整个 `$HOME`，批量下载后可能吃满内存；本机已关闭内容索引
  （`balooctl6 config set contentIndexing no`），恢复时改 `yes`。
- OpenVINO 的遥测 warning 无害（会往 `$HOME/intel` 写 consent 文件），可忽略。
- **`[tool.uv] cache-keys` 只列了 `src/aris/__init__.py`**：改 `pyproject.toml` 的依赖后，
  uv 仍认为 lock 已满足（`uv add` 只改 pyproject、静默不写 lock，装包时才报 ModuleNotFound）。
  先 `touch src/aris/__init__.py` 再 `uv lock`。

### 命名 / 导入

- 函数与模块同名会被包重导出遮蔽（`bootstrap()` vs `bootstrap.py`）→ 函数改名 `bootstrap_env`。
- 相对导入按**所在包**起算（N 个点 = 往上 N-1 层），不按模块全名猜：`aris/platforms/adapters/matrix/sync.py` 里
  `from ...dedup` 指向 `aris.platforms.dedup`，多写一个点就成了不存在的 `aris.dedup`；ruff 不解析导入，
  层级写错靠 `tests/test_import_boundaries.py` 逐条真实解析兜底。
- 可关模块的 `__init__.py` 不 `provide()` / 不 import 迁移；注册收进 `register()`，否则
  `load_all()` 会把关闭模块的服务 / 迁移带进来。

### WebUI / 前端

- HTML 转 markdown 别用 trafilatura（会抹平标题层级），用 BeautifulSoup 自写。
- Jinja 里 `job.items` 会解析成 dict 的 `.items` 方法 → 用 `job["items"]`。
- 「只刷新一次」的守门不能放 `sessionStorage`，终止条件放服务端。
- 鉴权不能前缀宽匹配（`/loginfoo` 可绕过 `/login`），用精确集合 + 前缀分离。
- marked.js 输出必须过 DOMPurify；SSE 一律 `tojson` + 文本节点。
- CPU 密集接口不要写成 `async def`（单 worker 会卡住整站）。

### 测试

- 别往全局迁移登记表塞测试用重名版本；写真实库的测试要在 `finally` 里清理。
- **别让测试依赖机器快慢**：超时 / 占位这类「抢先触发就改变行为」的阈值，测试里要显式给
  极端值（如首字占位给 3600 秒），不要用贴近实际耗时的默认值。否则单跑绿、全套偶尔红，
  且因果关系极难看出来（2026-12-08 踩过：`test_engine_custom_uses_role_text` 因默认
  `first_token_stall=5.0` 在负载高时先发了占位，导致报错文案不再补发）。
- **测试不许替实现补上缺的那一步**：若测试里手动做了实现本该做的事（典型：测试里
  `SET search_path` 而实现不设），测试会全绿而功能实际是坏的。写完测试要问：
  「这行是我为了让测试过加的，还是被测代码自己该做的？」（2026-12-08 踩过：记忆库的表
  全建到了 `public`，因为测试手动设了 `search_path` 而 `upgrade.run` 从不设）。
- 模块级 `skipif` 在**收集阶段**求值，早于 autouse fixture；依赖运行期探测的跳过条件
  写在用例里（先 `detect()` 再 `pytest.skip`），否则装了系统 PostgreSQL 的机器会假失败。

### CI / 发版

- fork 发起的 PR，`pull_request` 读取的是**基线仓库 base 分支上的** workflow 文件；
  `main` 上还没有 `.github/workflows/` 时，`release → main` 的 PR 不会触发任何作业，
  只能先绕过保护合并一次把 workflow 带进去（bootstrap），此后正常。
- fork 发起的首个 PR，Actions 可能要求在 PR 页面点一次 **Approve and run**（首次贡献者限制）。

### 外部服务

- DeepSeek 思考模式下必须回传 `reasoning_content`（不以是否带 tools 为条件），否则 400。
- Bing 直连三件套缺一不可：Firefox UA + 先访问首页取 cookie + 查询 URL 带 `form=QBRE`；
  真实链接要解 `/ck/a` 的 `u=` base64。

## 12. 路线与待定

**主线**：v1.0.0「跨越」= 全量待办一次做完（跨越式发展），核心仍是人格 / 角色载体；
记忆系统方案见 `docs/forAiDoc/MEMORY.md`。之后是语音链路（STT → LLM → TTS）。
**v1.0 的阶段划分、决策与施工入口见 `docs/process/v1.0.0-plan.md`（v1 施工总纲）**；
待办与阶段计划见 `todolist.md`（旧方案 `V1.0-PLAN.md` 已归档，不在仓库内）。

**已定方向（未实现）**：

- TTS 起步用 Edge TTS（免费），Azure TTS 备选；STT 待选型。
- 全双工会话：**v1.x 再做**（2026-11-26 移出 v1.0）；v1.0 只留 `full_duplex` 能力名与
  `FullDuplexAdapter` 接口文档，不建适配器 / 配置 / 语音入口。
- 知识库第二阶段：PDF 与混合检索。
- 文档站：**v1.1 再做**（单仓 `docs/`，VitePress；2026-11-01 从 v1.0 移出），未开工。
- 插件系统（**v1.1**）：先做原生插件（能力对标 AstrBot），之后做 AstrBot 适配层；适配层原子化隔离。
  v1.0 不做、也不预留接口；草案在 `docs/process/v1.1-plugin-system.md`。
- autorun 定时与主动任务：v1 内做，未开工。
- 全仓 mypy：随 S10.5 扩到 `src/aris`（见 `docs/process/v1/S10.5-mmcb.md`）。

**明确不做（短期）**：

- 场合与去向模型（含独白）：只写文档，不写代码。

**待定（不要替开发者做决定）**：

- STT 选型（候选：Groq Whisper / 通义听悟）——**v1.x 语音批次**再定，v1.0 不做 STT / TTS。
