# S9 消息平台（Matrix）

> 状态：已完成（2026-12-07；验收记录见 todolist #41）
>
> 代码入口：`src/aris/platforms/`（新）、`src/aris/webui/routes/platforms.py`（新）
> 事实查看：`aris services list`（platforms.*）；本地联调服 `tmp/matrix-server/`（Synapse，:8008，未提交）
> 上游契约：`docs/process/v1.0.0-plan.md` §4.4（全文）、§5.1 S9 行；todolist #39（已定项）

## 1. 一句话

Aris 第一次「活」在外部平台：Matrix 客户端账号（非 AS），`matrix-nio` 只封装现有能力；
平台抽象层保留（加平台 = 加 `adapters/<name>/` + registry 一行）。

## 2. 边界（§4.4 硬原则，本批不再重复论证）

- **角色 ↔ 实例排他**：一实例一角色；路由 = 实例 → cid → 该角色唯一会话；未绑定角色仍可前端对话。
- **send_message 自主性**：白名单内完全自主，不按发送者设闸；拒答 = 不调用。
- **平台回复一律经工具**；WebChat / TUI 流式直出不走工具（2026-12-03 定）。
- **单会话**：上下文不含平台内部 id，只有人类可读段头（连续段打，不逐条重复）。
- **决策不进对话 fallback**：`decision_batch` 门控本批降级到 probability（决策引擎 S11 接线）。

## 3. 硬规则（§4.4 定案摘要）

- 登录：密码 / token 双方式；**不申请 refresh token**；密码与 token 都落 `secrets.toml`；
  **device_id 由 homeserver 生成**，重登沿用、不自动轮换；401+`M_UNKNOWN_TOKEN` → 密码重登，
  失败标「需重登」不静默重试。
- 同步：`next_batch` 持久化续传；**event_id 去重**（平台层，DB 不做 LRU）；首同步不回放；
  离线回放按 `origin_server_ts`（60 min / 50 条，账号级，连接建立清零）。
- 发送：`txnId` 幂等；出站队列 `outbox.jsonl`（attempts > 3 标 failed 停发）；按房间串行。
- 重连三分类：可重连（网络/5xx/429）无限退避重试；需重登；不可恢复停止该账号（账号级隔离）。
- 退避：`min(2^n, 60)`±20%，连续 ≥10 次封顶 300s，成功重置。
- 停机：`stop_sync_forever` 等 10s 超时 cancel；先停入站再 flush 出站；PG 不停。
- 媒体：v1 只收图（`m.image`），`max_media_bytes` 默认 20MB（0 不限），超限占位不下载。
- 去重记录在数据库 `INSERT ... ON CONFLICT DO NOTHING`（平台层表）。
- E2EE：`e2ee = false` 默认；开启须页面写明三条限制（无交叉签名 / 丢 store 不可解 / 已验证设备限制）。
- **段头连续段打**：群 `[Matrix 群 | 小明]`、私 `[Matrix 小明]`、前端 `[TUI]/[WebUI]`；换人才再标；
  时间只在间隔超限时插（复用 S6 time_awareness）。

## 4. 施工任务

### T1 platforms 模块骨架

- 目录骨架（§4.4 定案原样）+ `contract.py` 五类型 + `config.py`（platforms.toml 解析校验）+
  `state.py` + `registry.py`（惰性 import）+ `__init__.register()` provide `platforms.start/stop/status/send`；
- `infra/modules.py` 加 ModuleSpec（`depends_on=("behavior",)`、`services=("platforms.",)`、
  `steps=("platforms",)`）；serve/steps.py 加 optional 步骤；seed `platforms.toml` 模板。

### T2 Matrix 适配器

- `adapters/matrix/`：auth / sync / send / media / naming / events / e2ee（可选）；
  nio 类型不越界（出包转 contract 类型）。

### T3 manager（账号生命周期）

- 六档状态机 + 退避 + 重连三分类 + 出站队列 + 优雅停机 + 账号级隔离。

### T4 别名与白名单

- `aliases.py` AliasBook（生成/清洗/去重/解析，唯一性按 cid）；白名单；私聊判定。

### T5 入站接线

- Inbound → `chat.submit`；段头连续段打；门控档位表（`always/only_trigger/direct/mention/slash/`
  `probability/decision_batch`——末档本批降级 probability）；`/#` 命令识别。

### T6 send_message 工具

- ToolSpec（target/text/quote）；别名解析失败列候选；每轮 ≤3 条、同目标 1s1 条；
  历史追加 assistant 条目；跨目标标 `[→ …]`；审计。

### T7 WebUI 消息平台页

- 对照 `message-platforms.html`：卡片网格（圆点+文字标签）+ 刷新/新建；`platforms.status`；
  platforms.toml 表单（token_env/密码进 secrets 提示）；「需重登」跳转。

### T8 验收

- 本地 Synapse 起服 → 注册测试用户 → 事件 fixture 单测 → 真机账号收发走查；check.sh 全绿。

#### 验收记录（2026-12-07）

| 项 | 结果 |
|---|---|
| 文件清单（contract/config/state/registry/manager/aliases/inbound/gating/tools/dedup/migrations + adapters 8 文件） | 全部就位 |
| 登录：无 refresh_token / device_id 沿用 / 401+M_UNKNOWN_TOKEN 重登 | 代码核验通过 |
| 同步：next_batch 持久化 / event_id 去重（DB ON CONFLICT）/ 回放窗口 60min·50 条 | 代码 + 单测通过 |
| 发送：txnId 幂等 / outbox attempts>3 停发 | 代码核验通过 |
| 重连：min(2^n,60)±20% / ≥10 次封顶 300s | 代码核验通过 |
| 停机：stop_sync_forever 等 10s 超时 cancel | 代码核验通过 |
| 媒体：max_media_bytes 20MB / 超限不下载 / m.image 识别 | 代码核验通过 |
| E2EE：默认 false / 开启 fail-closed | 代码核验通过 |
| 段头：群 `[Matrix 群 \| 小明]` / 私 `[Matrix 小明]` / 前端 `[TUI]` | 7 用例（test_source_header） |
| 服务面：platforms.start/stop/status/send | `aris services list` 可见 |
| serve 步骤：optional + resident + stop | dry-run 通过 |
| WebUI：消息平台页（卡片/状态点/弹窗增删改/图标）+ 配置管理并入设置页 | 页面 200，增删改实测通过 |
| **真机端到端** | manager.start → connected → send_message 工具 → 服务端 sync 确认收到 → 优雅停机（全通） |
| 全量回归 | 920+ passed / ruff + mypy 全绿 |

## 5. 不在本批

- E2EE 完整设备验证 UI（v1.x）；媒体发送（v1 只收图）；OneBot；群聊多角色（§4.22）；
  decision_batch 决策引擎（S11）；语音；WebChat 界面细节（S11）。

## 6. 时钟注意事项（本机 timedatectl 实测）

- 系统时区 UTC + NTP 现已同步（2026-12-06 双源比对一致）；回放窗口测试一律 fixture 注入
  `origin_server_ts`，不依赖真实时钟差。
