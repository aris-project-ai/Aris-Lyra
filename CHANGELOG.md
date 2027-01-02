# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 新增

- **批间打断**：她正在输出时来了新消息（静默窗口后成批），会直接停下当前回复、带着新消息重新组织一轮（被打断的残句不进历史），原话题随后自动接着讲完；输出中的消息流不再「等她说完才理你」。可在 `chat.toml` 关闭（`interrupt_enabled = false`）或调整单轮打断上限（`interrupt_max_per_turn`，默认 3）。配了 `decision_batch` 门控的聊天仍先过决策、判「说」才打断。

### 改进

### 修复

### 升级注意

## [0.8.2] - 2027-01-02

### 新增

- **决策模型门控**：可在 `decision.toml` 配置独立决策模型（`/v1/systemone` 等，与对话模型分离）。平台 `decision_batch` 门控将未触发消息攒批（静默 2 秒或满 8 条先到先判），判「说」时才唤醒主模型并一次性补写上下文；判「不说」只留在内存环形缓冲。没配决策模型或调用失败时按概率降级，默认 `mode = "off"` 不影响既有行为。
- **autorun 定时与主动任务**：新增 `autorun.toml` 与 `aris autorun list|add|enable|disable|run|rm`；支持 `once` / `interval` / `cron`（标准星期语义）、漏跑只补最近一次、备份冻结屏障与重启补跑，到期进入当前角色的会话队列；agent 可通过 `task_create` / `task_list` / `task_cancel` 为自己创建任务（每角色上限 50）。

### 改进

- **配置档移除**：S4 的多配置档（`data/config/<档名>/` + `active` 指针）整体撤下，配置一律平铺在 `data/config/` 根；读取顺序收敛为「用户文件 → 随包种子模板」。备份文件名与 manifest 同步去掉档 id，旧备份包仍可正常恢复。

### 修复

### 升级注意

- **配置档已移除，需手动平铺一次**：把 `data/config/<档名>/`（默认 `normalconfig/`）里的 .toml 合并回 `data/config/` 根——**同名文件以档内版本为准**（档内才是此前实际生效的）——然后删除档目录与 `active` 文件（如有）。未合并前档内文件不再生效，程序会按种子默认值运行并记 warning 提示。
- 新增 `autorun.toml` 由首次启动自动播种，无需手动处理；`decision.toml` 若沿用了旧键 `timeout_s`，请改为 `timeout_seconds`（默认 120 秒，适配本地小模型冷启动）。
