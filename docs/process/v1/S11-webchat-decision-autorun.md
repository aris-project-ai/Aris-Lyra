# S11 WebChat + 决策 + autorun

> 状态：未开工（契约正文已就位；施工任务待开工前重写）
> 代码入口：`src/aris/webui/`（WebChat）、`src/aris/core/llm/decision.py`、`src/aris/autorun/`（未建）
> 事实查看：`aris services list`
> 上游契约：本文件 §2 + `v1.0.0-plan.md` §4.1（WebChat 界面定案）

## 1. 一句话

把 `aris tui` 的能力搬进浏览器（WebChat），接上**决策模型门控**（自主回复 / 操作审批），
以及**定时与主动任务**（autorun）。

## 2. 契约正文（自 `v1.0.0-plan.md` 搬入，一字未改）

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
| `kind` | `basic`（注册的 handler）｜`agent`（prompt 注入会话，走完整 agent loop） |
| `trigger_type` / `trigger_expr` | 见「触发」 |
| `timezone` | IANA 时区，任务级 |
| `payload` | jsonb：agent = `{prompt}`；basic = `{handler, args}` |
| `fallback_action` | 决策不可用时的不依赖决策的路径（可空），见「决策门控」 |
| `gate` | `never` / `auto` / `always`，见「决策门控」 |
| `enabled` / `run_once` | `once` 执行完自动 `enabled=false` |
| `status` | `idle` / `running` / `failed` / `expired` |
| `last_run_at` / `next_run_at` / `last_error` | 运行状态 |
| `created_by` | `webui` / `cli` / `agent` |
| `created_at` / `updated_at` | 时间一律存 UTC（`timestamptz`），展示按任务时区 |

**触发**

- `once`：ISO8601 时间点；`interval`：秒；`daily`：`HH:MM`；`weekly`：星期几 + `HH:MM`；
  `cron`：五段表达式。
- **cron 星期对外按标准 crontab 语义（0/7 = 周日）**，内部换算成 APScheduler 的「周一 = 0」——
  不换算会整体错一天，这条写进实现注意事项。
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
- 投递形式：普通消息进会话历史（与 DSH 一致），带 `source=autorun` 标记供审计与 UI 区分，
  **不伪装成用户消息**。

**决策门控**

- `basic` 任务默认 `gate=never`：不经过决策模型，直接执行。
- `agent` 任务默认 `gate=auto`：到期先问决策模型（boolean，输入 = 任务上下文 + 最近对话摘要）
  → 要说话 / 做事才唤醒大模型；不要则只记审计与日志，**不消耗大模型**。
- `gate` 三档：`never`（跳过决策）｜`auto`（有决策模型就用，默认）｜`always`（必须决策，没有就失败）。
- **失败语义（2026-11-01 定，对齐 LLM fallback 纪律）**：
  1. **配了但调用失败**：可重试错误（429 / 5xx / 超时 / 网络）按退避**重试 1 次**；
     不可重试错误（鉴权 / 配额）不重试；仍失败进入第 3 步。
  2. **压根没配决策模型**：直接进入第 3 步。
  3. 第 3 步 = **任务声明的、不依赖决策的路径**（`fallback_action`：投递固定文案 / 调 basic handler）；
     没有声明则 **error 日志 + 本次不执行**，绝不静默降级成「总是说话 / 总是执行」。
- 决策判定为「不说话 / 不做事」是正常结果，不是失败。

**Aris 自建任务**

- 提供 agent 工具：`task_create` / `task_list` / `task_cancel`（`created_by=agent`）。
- 只能操作本 `cid` 下、由 agent 创建的任务；**不能创建 `basic` 任务**（basic 是内部 handler）。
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

### §4.1 WebChat 布局（自 `v1.0.0-plan.md` §4.1 后半段搬入，一字未改）

- **WebChat 布局（2026-11-03 定，2026-11-28 按开发者草图细化）**：与 Dashboard **同一外壳**（侧栏 + 主区，无顶栏），
  顶部保留 **`Dashboard | Chat` 分段切换**；切到 Chat 后，侧栏导航项换成**角色列表**（一行一个，
  头像位预留、头像功能 v1.x），点角色即切到该角色的会话。
  **顶部「No sessions」**：不做会话标签栏，**拟人 + 单一会话，不能让人直接回溯对话**；
  **「No sessions」是无会话时的空态文案（开发者 2026-12-03 澄清）**，有会话时头部显示什么待定（S11 落地前定）；
  `/history`（§4.26）是**运维只读**，不是「开多个对话来回切」。**群聊留 v1.x**。
- **抄 DeepSeek Harness = 只抄界面 / 交互 / 信息架构（2026-11-28 定）**：**不抄代码 / 组件 / 架构**
  （Harness 是 React SPA + pnpm workspace；Aris 是 Jinja SSR + Alpine + 单页，**不引入 SPA，架构不改**）。
  **动手做 WebChat 前必须先翻看 DeepSeek Harness 的实现源码**，对照界面行为与交互细节；
  只看它怎么呈现，不抄实现本身（开发者 2026-12-04 叮嘱）。
- **消息流**：**自己消息从右侧起、Aris 消息从左侧起，但都不是气泡**（**整行、非左右气泡**）；
  圆形头像 + `Name` + 消息正文；**来源标记**如 `Character 2 --> Platform name`（角色 → 平台/房间）。
- **工具组 `Do something`**：汇总容器，**显示调用了什么工具 + 几次**（例：3 次工具、2 次联网搜索、5 次思考）；
  展开可滚动；**错误工具用红色标题 = 哪个工具 + 发生了什么错误**。
- **思考档位**：`thinking.efforts`（`off / low / high / max`），**角色级**——此处开 = 同角色别处也开（单一会话下全局生效）；
  `off_supported=false` 时按 §4.3.1 隐藏。
- **输入区**：`+` 传**图片 / 文件**（v1 只图片）；**从 `+` 到 `Model` 的大段空白就是输入框**；
  `Model` 旁小字 **`context percentage`**（**目前只展示百分比，以后再加功能**）；
  **点 `Model` 弹浮层**：模型列表 `provider/model` + 下面 **`Thinking off / low / high / max`** 分段（角色级）。
- **Send / Stop**：**Send = 发送图标**，**Stop = 圆心正方形**（约定俗成）；**点一下 = 优雅停止，点两下 = 强制停止**。
  **不做 `/#stop`**；**已执行工具不回滚**。
- **待发预览条（QueueDock）**：**只在当前轮流式期间出现**，输入框上方，**不限制条数**（队列上限仍 `queue_max_messages=200`）；
  **只显示当前 WebChat 里、你本人还没被读到的待发**，**不显示 Matrix 其它人发的**；
  **内容截断 + 两个动作**：**左 Delete（撤回我还没读到的，不发出不进历史）**、**右「立即停止当前输出并发送」**
  （**强制打断当前输出 + 立刻接新消息**，与 Stop 圆钮的优雅 / 强制**同一套中断**，**不是 steer，steer 注入当前轮留 v1.x**）。
  **编辑待发**留 v1.x（不在删 / 发之间加按钮）。**没输出时不显示，直接发**；**流式 + 有内容**才能点发送进排队。
  **不做大面板 / 排序 / 拖拽 / 批量**——拟人说法是「我还没读到的消息 / 打断换话题」，不是任务队列。
- **WebChat 不改其它设置（2026-11-28 定）**：叫 WebChat 不叫 WebSetting——**只做会话级快捷项**
  （模型 / 思考档位 / 调试开关 / 停止 / 队列）；**写 TOML 的全局配置一律回 Dashboard 设置页**；
  `advanced` 只作用于设置页，`experimental` 进实验室 tab，热生效只有真提供 `reload()` 的项 `apply=hot`。
- **调试信息做成用户可选开关（2026-11-03 定）**：**思考链 / 工具调用 / 记忆命中**三项各自一个开关，
  用户想看我全给、不想看就全隐；开关状态随 GUI / WebUI 的前端状态保存（`<data>/state/`），不进 `<data>/config/`。
  默认值：三项全关（日常界面保持干净）。
- WebChat 的最终渲染**放到记忆与多模态之后**做（消息气泡要显示图片/语音/记忆相关 UI），
  先拆壳，后长肉。
- **空态 / 错误态 / 加载 / SSE 断线重连**：**已按 §4.27 + `WEBUI.md` 最后收敛，不再等图，不过度设计**；
  §4.27⑧ `_state_loading/_state_empty/_state_error.html` + §4.27⑬ 报错文案四态 + `onopen` + 断线分隔 + 插分隔不补历史 + 连接态分开；参考 root 截图 + `docs/process/assets` + `MEMORY.md` §15。
- 所有路由仍走 `core.call`；鉴权、SSE、XSS 规则沿用现有约定。
- 草图原件存在 `docs/process/assets/webui-2026-11-01/` + `docs/process/assets/webui-2026-11-28/`（桌面全宽 / 折叠轨 / 手机 / 设置页 /
  分类条 / 工具开关），实现时照图对。

**路由的「可预期失败」不许冒成 500**（`S8` 起逐个收口）：

- 已修：`llm.fetch.plan` 缺 API key 抛 `AuthError` → 现返回 `{"error": ...}`，页面显示可读提示。
- 待查并收口：`llm.fetch.apply` / `/providers/{pid}/fetch/apply`、知识库上传与检索失败路径、MCP 页面、
  以及任何「网络 / 鉴权 / 必填配置缺失」的 WebUI 路由。
- 原则（对齐 AGENTS §6）：**可预期失败 = 页面给可读提示 + 记日志；只有真正的编程错误才允许 500**。
  收口时顺带补一条回归测试。

## 3. WebUI 大修（S11）

> 开发者 2026-12-23 定：S11 要大修 WebUI，先把 htmx 试点写进本批。
> 本节只定试点范围与验收，**不预先宣布最终选型**。

### 3.1 htmx 试点

**为什么试**：现有外壳是 Jinja SSR + Alpine + UnoCSS，筛选 / 分页 / 表单提交都是整页刷新。
htmx 只加一层「局部换 HTML」，不引入 SPA、不引入 JSON API，和「前端是壳、业务在后端」的架构一致。

**试点页面：`/history`（小会话 / 大会话）**

- 只做只读交互：切换视图、加载更早的消息、会话 / 大会话切换；
- 理由：分页游标（`before_seq` / `before_time` / `before_session`）已经存在，边界清楚，
  不碰写操作，失败也不会污染数据。

**试点边界**

- htmx 单文件 vendor 进 `src/aris/webui/static/htmx.min.js`（产物入库，运行时不拉 CDN）；
  **不改 Node 构建链**，UnoCSS 管线不动；
- 链接与表单仍是普通 `href` / `method`，htmx 只做渐进增强：**禁用 JS 时整页刷新照常工作**；
- 路由按 `HX-Request` 请求头决定渲染整页还是片段（同一个 URL，两种视图）；
- 片段模板继续用 Jinja + `t()`，不新增前端状态层；Alpine 只管纯浏览器状态；
- 所有数据仍经 `core.call`，不新增业务逻辑。

**验收**

- 点「加载更早」/ 切视图时无整页刷新，URL 仍可直达、可后退；
- 无 JS 时行为与现在一致；
- `TestClient` 覆盖：带 `HX-Request` 返回片段、不带返回整页；
- 记录引入前后的 JS 体积与页面响应时间，作为是否铺开的依据。

**试点后的决策点**：通过则 S11 后续页面逐步采用；不通过就退回纯整页刷新。
若最终更看重「一个库管状态 + SSE」，再比较 Datastar（SSE-first，单文件）。
