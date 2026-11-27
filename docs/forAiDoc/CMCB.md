# 跨模块通讯总线（CMCB）

> 状态：契约
> 代码入口：`src/aris/core/bus.py`
> 事实查看：`aris services list`

> 2026-08-12 定案并落地。本文档是跨模块通讯总线（CMCB）的**唯一权威说明**，
> 后续改动 bus 相关代码或新增服务时，须同步更新本文件。
>
> **命名沿革**：本层原名「统一通讯层」，2026-09-18 按职责定名
> **「跨模块通讯总线」（Cross-Module Communication Bus, CMCB）**，
> 2026-09-19 文档统一改名（本文档由 `BUS-ARCHITECTURE.md` 更名而来，
> 历史提交与 PROGRESS 旧条目仍用旧名/旧文件名，属预期）。
> 代码侧**只改称谓、不改标识符**：模块文件 `core/bus.py`、函数名、
> 服务名全部保持不变——服务名前缀是模块名、函数名不含 `aris`，
> 当初即为降低改名成本而设计。

## 背景与动机

项目早期模块间直接 `import` 互相拉通（`chat.session → behavior → core.llm`），
存在三个问题：

1. **耦合**：后期加模块（auto 定时任务、memory、voice、character）时，
   模块间会形成蜘蛛网式依赖。
2. **不可观测**：模块间互相调用了什么、耗时多少、成功与否，完全不可查，
   后期做 WebUI 监控无从下手。
3. **不可替换**：想 mock / 换实现（如测试时替换 LLM）需要改调用方。

**最终决策**：在 `core/` 建立跨模块通讯总线 `bus`（CMCB），所有模块间通讯
（同步服务调用 + 事件广播）统一经过它。

## 关键决策记录（防止后人走回头路）

### 1. 为什么不用 C 做通讯层（已否决，勿再提）

曾设想用 C 语言加子模块做跨模块通讯总线（CMCB），所有通讯经 ctypes 中转。
**否决理由**（商讨结论）：

- ctypes 传复杂对象（dict / Message / ToolCall）需要序列化，每次通讯
  多两趟序列化开销，且要维护一层 C 胶水类型。
- 通讯是逻辑编排问题，不是性能问题；Python 层函数调用开销极小。
- 与 AGENTS.md 既定哲学冲突：KISS + 轮子哲学 +「重活用成熟库」。
  项目已明确否定过「用 C 做配置解析」，通讯中转是同类问题。
- C 扩展跨平台（Arch x86_64 / Termux aarch64）要维护两套编译，
  与「可维护性最高优先级」目标冲突。
- 后续商讨进一步澄清：即便 C 只「流经不接手」（只统计不转发），
  统计只需元数据、不涉及消息内容，Python 层完全足够。
- 除非未来明确需要 C 语言实现或实测Python通信层延迟较大，
  否则不使用 C 语言通讯层

**C 子模块定位不变**：只做性能敏感点（Embedding 推理、GraphRAG 算子、
音频 DSP 等），维持 `csrc` 现有「可选编译、失败降级」模式。

### 2. 为什么用「实例自注册」而非集中注册

两种方案权衡：
- 集中注册（`core/__init__.py` 统一 `provide`）：一眼可查全部服务，
  但实例需层层传递到注册处，组装复杂。
- **实例自注册（采用）**：核心类（LLMEngine / ToolRegistry / AgentLoop）
  在 `__init__` 里自行 `provide` 自己的方法。创建即注册，最不易遗漏；
  重名覆盖会打 warning 日志，可发现重复实例化问题。

### 3. 命名规范

- **服务**：`domain.verb`，2~3 段，如 `llm.stream`、`tools.execute`、`loop.run`、
  `store.vector.search`、`llm.providers.load`。
- **事件**：`domain.event`，2 段，如 `mcp.tools_changed`（已实现）、`memory.saved`（规划）；
  跨模块的系统事件用 `system.`（`system.freeze` / `system.thaw`），此时 `system` 不是模块名。
- **前缀是功能域，不是目录名**：多数等于顶层模块（`store` / `knowledge` / `mcp` / `character` / `webui`）；
  `core` 与 `behavior` 下的能力用自己的名字（`llm` / `audit` / `http` / `loop` / `tools` / `skills`）。
- **代码标识符不含 `aris`**：项目名随时可能改，服务名、事件名、函数名都不带项目名，减小改名成本。

## 架构总览

```
模块 A ── core.call("llm.stream", req) ──┐
                                         ├──> core.bus ──> 已注册服务
模块 B ── core.emit("memory.saved", p) ──┘         │
                                                   └──> core.audit（记录流水）
```

- 服务调用（call/provide）：同步、一对一、有返回值
- 事件（emit/subscribe）：一对多、解耦、同步分发（当前无跨进程需求）
- 审计（audit）：每次通讯记录时间戳/目标/耗时/成败，环形缓冲可查

## 代码位置与 API

### `src/aris/core/bus.py` —— 服务注册表 + 事件总线

```python
from aris.core import call, emit, provide, subscribe, query_recent, query_summary, has_service

# 注册服务（实例自注册，重名覆盖 + warning）
provide("llm.stream", engine.stream)

# 调用服务（同步；缺失语义见下文「缺失三态」）
result = call("llm.stream", request)

# 服务存在性检查（供启动自检等场景；不要用它替代模块开关判断）
provided = has_service("llm.stream")

# 事件订阅与发布
subscribe("memory.saved", handler)   # handler(payload)
emit("memory.saved", payload)

# 审计查询
records = query_recent(limit=50)     # 最近流水（新→旧）
summary = query_summary()            # 聚合统计
```

**健壮性保证**（对应「后期加模块也稳」的需求）：
- 服务缺失按**三态**处理（见下节）：只有「归属模块本次没装配」才返回 `None`；
  「模块已装却缺服务」与「前缀拼错」抛 `ServiceMissing`，附 `difflib` 模糊建议
  （"是不是想调用: xxx"）。
- 服务执行抛异常：透传异常给调用方，但先记审计 `ok=False`。
- 事件无订阅者：静默丢弃（事件是松耦合通知，不强求接收方）。
- 事件单个订阅者异常：不影响其他订阅者（逐 handler try/except）。
- 审计记录失败：静默降级，绝不拖累业务调用。
- 线程安全：注册表/订阅表都用 `threading.Lock`，为将来 auto 模块的
  后台线程调用预留。

### 缺失三态（2026-11-11 定）

**动机**：过去所有缺失都返回 `None` + ERROR 日志，把两类完全不同的事混在一起——
「模块关着，服务本来就不该有」是预期降级，「模块开着，服务却没了」是装配 bug，
「前缀拼错」是笔误。调用方（尤其是 `call(...) or {}` 的宽容写法）无法区分。

**判定顺序**（`call` 找不到服务时）：

1. 前缀能反查到归属模块，且该模块**本次没装配** → debug 日志 + 返回 `None`；
2. 前缀能反查到归属模块，且该模块**已装配** → 抛 `ServiceMissing(service, owner)`；
3. 前缀属于 core 常驻域，或前缀根本不存在 → 抛 `ServiceMissing(service, owner=None)`。

**归属映射**：直接用 `infra/modules.py` 的 `ModuleSpec.services`（模块 → 服务名前缀），
反查出「前缀 → 模块」。不新增第二份映射表；新模块只要声明 `services=` 就自动纳入。

**装配集从哪来**：`serve.assemble()` 把 `resolve_modules()` 的**实际装配结果**注入总线。
因此 `--skip` / `--only` 让「配置说开、实际没装」也表现为预期降级；**不读
`modules.toml`**——读盘只能知道「配置说开」，不能知道「这次真装了吗」。

**没跑过 `assemble()` 的场合**（直接 `import aris.core` 的脚本）：保守保持旧行为，
miss 一律返回 `None`。好处是裸用总线的脚本不会被新语义打断，代价是这类路径没有三态收益。

**`ServiceMissing`**：继承 `RuntimeError`，字段 `service` / `owner` / `suggestions`，
消息里同时给出「归属模块」与最相近的已注册服务。CLI 顶层与 WebUI 路由各接一次，
转成非零退出 / 错误页；其余调用点不写兜底——装配 bug 应该炸在看得见的地方。

**为什么不做 `call_required()` 双方法**：双方法把「这个服务是否可选」的判断交给调用点，
而可选性其实由**模块开关**唯一决定；两套真相必然漂移，且全仓调用点要人工逐个判断。
三态让总线用机器可读的事实自己判断，调用点零改动。

### `src/aris/core/audit.py` —— 审计统计层

- 内存环形缓冲（`deque(maxlen=2000)`），只留最近 2000 条，防内存膨胀。
- `AuditRecord`：kind（call/event）、target、ts、duration、ok、detail。
- 全局单例 `default_audit`，bus 直接调用。
- 聚合统计：按目标合并（count / total_ms / avg_ms / errors）。

## 服务清单

**本文件不再维护服务表**——清单必然漂移，看命令：

```bash
aris services list
```

契约层面只保留三条：

- **注册方式**：核心类在自己的 `__init__` 里 `provide` 自己（实例自注册）；可关模块的模块级
  `provide()` / 迁移登记收进模块级 `register()`，由组装根 `serve.assemble()` 按模块开关显式调用；
  包 `__init__.py` 只做定义 / re-export，不产生注册副作用。`core` 是常驻基础设施，保持 import 即注册。
- **依赖核验**：各模块声明 `REQUIRED_SERVICES`，由 serve 的 `services` 步骤统一核验，
  缺一则记 ERROR 并以非零码退出。
- **只有注册到总线的东西才算服务**：注册在 `ToolRegistry` 里的工具（如 `activate_skill`）
  不是服务，它们经 `tools.execute` 执行。
- **import 边界守门**：`tests/test_import_boundaries.py` 禁止**跨业务模块直接 import**；
  放行 `core` / `infra` / 组装根 `cli` / `serve` / **迁移登记** / **运行时依赖注入**（`chat → behavior`）；
  `serve` 只有 `cli` 入口与测试可 import。
- **`ToolSpec`**（`core/tools.py`）：`name / description / parameters / fn / owner / needs_context / enabled`
  + §3.9（2026-11-27，契约已定、S7 落地）`concurrency_safe`（可选，不写不可并行）/ `read_only` / `timeout_s` / `max_result_chars`；
  统一 `ToolResult`；默认串行 + 并行实验性 `tool_call_concurrency`；eager `chat.toml eager`；详见 §3.9。

> 曾规划 `browser.close` / `browser.cleanup`，因浏览器链路（Playwright）整体删除
> （2026-08-12，见 `docs/forAiDoc/WEB-SEARCH.md`），不再需要。

## 迁移状态

### 已迁移（第一批：核心链路，贯穿 chat/behavior/core.llm）

- `behavior/loop.py`：内部改**直接调**注入的 `self.engine` / `self.registry`（同一份装配对象，
  v1.0 M1 上收后是进程级共享实例——避免共享单槽服务被别的会话顶掉），仍注册 `loop.run`
  供外部经总线用。
- `chat/session.py`：经注入的运行时用 loop（`loop.run` 服务保留）。
- `cli.py` `llm test`：调 `llm.stream` 走总线。

### 已迁移（第二批：character，2026-08-12；v1.0 M2 起为按 cid 的角色载体）

- `character/__init__.py`：模块级注册 `character.system_prompt(cid)` / `character.list` /
  `character.resolve`；人设来自 `data/characters/<cid>/character.toml`（加载器 `character/carrier.py`）。
- `chat/session.py`：默认系统提示词从本地硬编码改为
  `call("character.system_prompt", cid)`（`cid` 缺省时先经 `character.resolve`；服务缺失才用兜底文本），
  `--system` 可覆盖；显式 `--system` 不触碰角色目录。
- `chat/__init__.py`：删掉包级直引 `ARIS_SYSTEM_PROMPT`（原属总线违例）。

> 注：character 无核心类实例，模块级注册收进 `register()`，由 `serve.assemble()` 显式调用；
> 服务注册表是全局的，模块加载顺序无关紧要——session 在构造时经 call 获取即可。

### 已迁移（第三批：Skills，2026-08-12）

- `skills/manager.py`：`SkillManager.__init__` 内 `provide("skills.menu")` +
  把 `activate_skill` 注册进 registry（同 ToolRegistry 类的实例自注册模式）。
- `chat/session.py`：工具启用时创建 `SkillManager`，把技能菜单追加进
  system prompt；模型激活 skill 后其工具注册进同一 registry。
- 设计边界：skill 的发现/激活是 session 的装配动作，不额外走总线；
  skill 内的工具执行经现有 `tools.execute` 服务统一处理。

### 已迁移（第四批：WebUI 管理层业务，2026-08-30）

- 背景：WebUI 属管理层 UI，此前若直接跨模块 import 会违反总线规则。
- 服务落位：
  - `core/llm/manage.py`（新建）、`core/llm/fetch.py`（追加）：注册全部
    `llm.providers.*` / `llm.fetch.*` 服务，接管提供商/模型管理，写回统一走
    `fetch.write_providers`（tomli-w 结构化防注入）；原 `llm.retired.*` 已在 v0.4.4 W5
    退役，改为只读的 `llm.missing.list`（`data/state/llm-list-missing.json`）。
  - `behavior/skills/manager.py`（追加）：注册 `skills.*` CRUD 服务，
    技能目录用包内绝对路径 `SKILLS_DIR`，与运行时同源、与 CWD 解耦。
  - `core/bus.py`（追加）：注册 `audit.recent` / `audit.summary`（内部封
    装 `query_recent` / `query_summary`，webui 不直连 `core.audit`）。
  - `core/bus.py` 新增 `has_service`（公开），供启动自检使用。
- **webui 全部 9 个路由文件改走 `core.call`**，不再直接 import 任何
  `core.llm` / `core.audit` / `behavior.skills` 业务函数。
- `webui/__init__.py` 的 `create_app()` **只搭 HTTP 层**：注册触发与自检已上收到
  组装根 `serve.assemble()`（2026-09-19，见 `docs/forAiDoc/SERVE.md` 第 7 节），
  避免同一份「需要哪些服务」的清单散在多处漂移。
- **基础设施例外（可直连，不算模块间通讯）**：
  - `aris.infra.settings.get_settings()`（`data_dir` 等启动级配置）。
  - `aris.infra.toml`（模块级 toml 读取/写回，配置页用）。
  - 除此之外 webui 与任何模块的数据交换一律经总线。

### 明确不走总线（设计边界）

- **对象构造 / 装配**（依赖注入）：`session` 构造 `BrowserManager`、
  `ToolRegistry`、`AgentLoop`，`register_builtin_tools` 注册工具——
  这些是装配动作，直接 import 引用，不视为「模块间通讯」。
- **同模块内部调用**：`behavior` 内部各文件间（browser/web/tools）互调，
  不走总线（同一模块无需解耦）。
- **CLI 组装**：`cli.py` 创建 engine/session，属于组装根，保持直接引用。
- **纯数据/类型引用**：`Message`/`ChatRequest`/`ToolDefinition` 等
  数据结构跨模块共享，import 类型即可，不经总线。

### 例外登记（2026-10-29）

以下直连是**有意保留**的例外，不算模块间通讯。新增例外必须先在表里登记并写清边界，否则视为违例。

| 直连 | 为什么不走总线 | 边界 |
|---|---|---|
| `knowledge/migrations.py` → `store.migrate` | 迁移以「注册函数」形式在 import 时登记（`Migration` 含建表函数），总线只承载可调用服务，不适合承载迁移注册 | 只允许 `knowledge → store`；禁止反向 |
| `chat/session.py` → `behavior`（`BehaviorRuntime` / `LoopEventType`） | 会话经构造注入拿运行时，属对象构造 / 依赖注入 + 纯类型引用 | 只取类型与注入实例，不在 chat 内直接调 behavior 内部函数 |
| `aris.infra.settings.get_settings()` / `aris.infra.toml` | 配置是基础设施，三层三源本身即一层，不是模块间业务通讯（WebUI 配置页同） | 只读写配置；不要借此绕过业务服务 |
| `serve/__init__.py`（`assemble()`）→ 各所有者模块 | 组装根是唯一 import 触发点；serve 只被入口与测试使用，**不被任何模块 import** | serve 不对外提供查询服务 |
| `tests/conftest.py` → `serve.assemble()` | 测试也是宿主，需注册全部服务再建 app | 仅测试 |

> 事件总线目前只有 `mcp.tools_changed` 一个发布者、无总线订阅者（WebUI SSE 用自有 broker）；
> 首个真实订阅者随 memory / voice 落地，暂不新增事件面。

### 未迁移（遗留，后续视需要处理）

- ~~`session.py` 中 `self.browser.close()`、`cleanup_stale_browser_processes()`~~
  → **已随浏览器链路删除**（2026-08-12），无需处理。
- ~~`loop.set_model`~~ → **已删除（v1.0 M1，2026-10-07）**：模型 id 不再存 loop 实例
  （共享实例存模型 = "最后一个会话的模型"），改由 `iter_events(..., model_id=...)` 按调用传。

## 后续待办

1. **事件总线首个真实使用者**：memory 模块入库成功时 emit
   `memory.saved`；voice 就绪时 emit `voice.ready`，验证事件链路。
2. ~~**WebUI**~~ → **已完成（2026-08-30）**：webui 管理层业务全部走总线
   （见「第四批」），审计查询 `audit.recent` / `audit.summary` 服务化并被使用。

> 枚举/魔法字符串收口与配置集中化**已完成**（2026-08-12）：
> 7 组隐式枚举收为 StrEnum，可调参数进 `config/*.toml`，见 `docs/forAiDoc/CONFIG.md`。

## 验证方法

- 单元级：`test_bus.py`（注册/调用/覆盖/异常/事件/审计/模糊建议）已跑通后删除。
- 链路级：mock LLM 的 agent loop 测试（`test_loop_bus.py`）验证
  delta→tool→delta→done 事件序列 + 审计计数，跑通后已删除。
- 端到端：`uv run aris llm test` 真实流式调用验证（走总线）。
- 回归：`uv run aris chat` 真实对话含工具调用。
