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

