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
- **决策不进对话 fallback**：`decision_batch` 门控已由 S11.2 接线——未触发消息进待判队列（静默 2s / 满 8 条先到先判），
  判「说」才唤醒主模型；没配决策模型或调用失败时按 probability 降级（§4.12 / `S11.2-decision-autorun.md`）。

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
  `probability/decision_batch`——末档 S11.2 起进待判队列）；`/#` 命令识别。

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

#### 别名链路补接线（当前状态）

上表验收走的是直发路径，未覆盖「同步快照 → 别名簿 → `send_message` 按别名解析」这条链。现已补齐：

- 同步循环的相对导入层级修正（原 `from ....dedup` 实指 `aris.dedup`，首条入站消息即崩）；
- 房间快照回调 → 别名簿原地重建（手填名优先于运行时自动名）、`m.direct` 私聊识别（joined 恰好 2 人）、入站显示名回填、首同步不回放、图片下载接线、自动入群；
- `send()` 按别名解析目标，54 个平台单测通过（含走完整条链的用例）。

**真机复验（本地 Synapse `tmp/matrix-server/`）**：以真实账号向私聊与群聊发消息，逐项通过——
自动入群、`m.direct` + joined==2 私聊判定、显示名回填、别名簿重建、`send_message` 按别名真发回 Matrix、
图片附件落盘。复验同时暴露两个单测未覆盖的真 bug 并已修复：
① `tool_specs()` 先于 `start()` 装配时 `start()` 另建 `AliasBook` 对象，导致工具永远拿着空簿；
② `media.download_image` 同时传 `mxc` 与已废弃的 `server_name`/`media_id`，触发 matrix-nio TypeError，收图必失败。

`ToolContext.trigger` 无人赋值导致 `quote` 与来源别名回退为空操作（#71）、别名簿跨账号 / 跨角色共用（#72）另记待办。

## 5. 不在本批

- E2EE 完整设备验证 UI（v1.x）；媒体发送（v1 只收图）；OneBot；群聊多角色（§4.22）；
  decision_batch 决策引擎（S11）；语音；WebChat 界面细节（S12）。

## 6. 时钟注意事项（本机 timedatectl 实测）

- 系统时区 UTC + NTP 现已同步（2026-12-06 双源比对一致）；回放窗口测试一律 fixture 注入
  `origin_server_ts`，不依赖真实时钟差。

## 契约正文·平台协议（自 `v1.0.0-plan.md` §4.4 前半段搬入，一字未改）

- **v1 只做 Matrix**（2026-11-13 定，替代原 OneBot v11 方案），平台抽象层保留。OneBot **v1 不做**：
  2026-11 起 NapCat 停更、SnowLuma 转私有，剩下的 LuckyLillabot 用户体量小，协议端生态不稳定，
  不适合作为 v1 的唯一外部渠道。将来若做，目标是 **OneBot v11**（v12 仍在开发，不混称「OneBot」）。
  选 Matrix 的原因：开放协议 + 公开的 Client-Server API + 成熟的 Python 客户端库（`matrix-nio`），
  不需要依赖某个第三方 QQ 客户端运行时；个人自建 homeserver 就能长期跑，也不涉及非开源实现的许可问题。
- 多账号支持在设计内；所有输入进入该角色的**同一会话**，串行排队（不并行改历史）。
- 平台连接配置走**消息平台专用页**（不进「统一连接」页，也不进通用设置页）；
  消息平台 UI 不套用通用能力注册表。
- **角色 ↔ 平台实例（2026-11-03 定，多角色的关键）**：
  - 一个角色**可以绑多个实例**（如 Matrix + Discord），但**同一个实例只能属于一个角色**——
    「同一个平台」指**同一个实例**，同一协议类型下开了多个（如两个 Matrix 账号）算不同实例，可以分给不同角色；
  - 将来可能放宽成「不同角色共用一个实例」（需共享会话，类似群聊），v1.x 再议（§4.22）；
  - 入站消息的路由因此变成确定的：**平台实例 → 角色（cid）→ 该角色的唯一会话**，不需要猜；
  - 未绑定任何实例的角色不会收到平台消息，但**仍可从 WebUI / CLI 对话**；
  - 前端**不受**这个排他限制：前端是管理视图，选中哪个角色就跟哪个角色说话；
  - **群聊（多个角色进同一个群）与排他规则冲突**，v1.x 单独设计（§4.22）；v1 不做。

**Matrix 接入口径（2026-11-13 起，协议细节已核对 Matrix Client-Server API）**

- **账号形态：客户端账号，不做 application service（AS）**。AS 需要 homeserver 管理员注册
  `as_token` / `hs_token` 与用户 / 房间命名空间，对个人部署是多余门槛；`matrix-nio` 本身也是 client 库。
- **登录（2026-11-13 定）**：两种方式，都只封装 `matrix-nio` 已有能力；**v1 不做 OAuth2**
  （`nio` 不支持，Matrix 的 OAuth2 在 v1.15 引入、设备授权码在 v1.18 引入，留以后自写）。
  - **用户名 + 密码**：调 `POST /_matrix/client/v3/login` 的 `m.login.password`（`nio` 的 `login()`），
    带 `initial_device_display_name`；**不申请 refresh token**——`nio` 的 `LoginResponse` 不解析
    `refresh_token` / `expires_in_ms`，要拿就得自己发 HTTP，超出「只封装现有能力」的范围。
  - **粘贴 access token**：用 `restore_login()` 接管；设备身份靠 `GET /account/whoami` 返回的
    `device_id` 补全，不要求用户手填。
  - 密码用于换取 token，**并落盘**（2026-11-13 定：与 API key 同等对待，直接存 `secrets.toml`，
    如 `MATRIX_MAIN_PASSWORD`；不需要「记住密码」开关，用户删掉该键即为不存）；token 值同样只进
    `secrets.toml` 的 `[platform.<账号 id>] access_token` / `password`，`platforms.toml` 不写密钥引用。
  - **token 失效（401 / `M_UNKNOWN_TOKEN`）的处理**：有密码就用密码重登，**沿用已持久化的
    `device_id`**（不像 AstrBot 那样换新设备，否则 E2EE 状态接不上）；没有密码或重登失败就标记账号
    「需重新登录」并在页面提示，不静默重试到天荒地老。
- **`device_id` 由 homeserver 生成，客户端不自造**（2026-11-13 核对 Element Web / FluffyChat 源码：
  两者都不传 `device_id`，登录后取返回的 `device_id`；Element X 的 ruma 在必须客户端生成时用
  10 位 `[A-Za-z0-9]`）。首次密码登录不传，把返回值持久化；之后重登一律带同一个 `device_id`
  （Matrix 对 soft logout 的要求），**不自动轮换**。WebUI 提供「重置设备」，并警告 E2EE 开启时
  旧加密历史将不可解。Olm / Megolm 状态按这个 id 归位，换 id 等于换设备。
  - **不自动轮换的理由与唯一例外**（2026-11-13 核对）：Matrix 规范的 soft logout 一节明确建议
    带着原 `device_id` 重新登录；轮换会让 Olm / Megolm 断代，其他客户端若只给「已验证设备」发密钥，
    新设备更读不到旧消息。轮换真正有用的场景只有两个——本地 crypto store 损坏、或服务端删过设备却
    残留 identity keys（tuwunel 1.9.2 修过这类 bug，并改为拒绝与之冲突的 `device_id`）——
    都属于异常状态，因此只保留手动「重置设备」，登录失败不自动换 id，只标记账号需重置。
- **收消息：长轮询 `/sync`**。首次同步不带 `since`，只用来建立房间清单 / 房间名 / 成员状态，
  **不回放历史消息**；之后的 `next_batch` 持久化到 `<data>/state/platforms/<account>/matrix.json`，
  断线重连带同一个 `since` 续传。事件按房间分 `timeline` 与 `state` 两段，消息只取 `timeline`；
  **按 `event_id` 去重**（规范明确同一事件可能因 API 不同被重复返回）。
- **离线消息回放（2026-11-13 定，两个值都可配）**：首同步（没有 `since`）**不回放**，只建房间 / 成员 /
  别名状态；续传时以事件自带的 **`origin_server_ts`** 判断，只处理最近 `offline_replay_minutes` 分钟内
  的事件（默认 **60**，`0` = 完全不回放），且每房间每轮最多 `offline_replay_max_per_room` 条
  （默认 **50**）；更早 / 超出的只记日志（按房间计数），**不进上下文、不回复、不写记忆**。
  两个键放 `[[accounts]]`（离线是账号级状态，各自的 `since` 各自算）；计数器在每次连接建立时清零。
  用事件时间而不是本地收到时间，否则补进来的旧消息会被当成「刚刚发生」，污染记忆时间线。
- **发消息：`PUT /_matrix/client/v3/rooms/{roomId}/send/{eventType}/{txnId}`**。
  `txnId` 由客户端生成、用于幂等（重试同一个 `txnId` 不会重复发送）；发送串行按房间排队，
  保证同一房间内顺序。文本用 `m.room.message` + `msgtype = "m.text"`，`body` 是纯文本回退。
  **回复**用 `m.relates_to.m.in_reply_to.event_id`；**@ 人**用 `m.mentions.user_ids`（Matrix 1.7+），
  同时在正文里带可读名字（老客户端只认正文）。
- **媒体**：图片先 `POST /_matrix/media/v3/upload` 拿 `mxc://` URI，再发 `m.image`（`url` + `body` 文件名
  + `info` 的 `mimetype` / `size`）；下载走 Matrix 1.11+ 的鉴权端点
  `/_matrix/client/v1/media/download/{serverName}/{mediaId}`，匿名旧端点已废弃。
  入站图片落 `<data>/` 后走 S6 的多模态内容块；加密媒体在启用 E2EE 时由 `matrix-nio` 负责解密。
- **入站媒体上限（2026-11-13 定）**：v1 只自动下载**图片**（`m.image`），账号级
  `max_media_bytes` 默认 **20 MB**，**`0` = 不限制**；明文事件先看 `info.size`，加密媒体以解密后
  实际字节数为准（事件里的 size 不完全可信），超限**不下载**、给占位并记日志。
  视频 / 音频 / 文件 v1 不自动下载，只给占位（需要时用户可在 Matrix 客户端里看）。
- **房间标识**：内部一律用 `room_id`（`!opaque:server`）；`#alias:server` 只在输入 / 显示时通过
  `GET /_matrix/client/v3/directory/room/{roomAlias}` 解析，不把别名当主键（别名可改、可删）。
- **私聊判定**：优先读账号数据 `m.direct`（用户 → 房间列表）；没有记录时用「房间内 joined 成员恰好 2 人
  （机器人 + 对方）」兜底；`[[chats]]` 的 `type` 可手工覆盖。**不靠房间名猜**。
- **E2EE（2026-11-13 定：默认关，按账号显式开启）**：加密房间的消息是 `m.room.encrypted`，
  事件内容在 `m.room.encryption` 状态下不可读。`matrix-nio[e2e]` 0.26 已从 libolm 切到 **vodozemac**
  （纯 wheel 依赖，无需系统库），支持 Olm / Megolm 与加密媒体；但官方能力表仍明示**不支持 cross-signing
  与 server-side key backup**。因此 v1 只做基础加解密，账号级 `e2ee = false` 为默认；开启时页面必须写清
  三条限制：机器人设备没有交叉签名、换机 / 丢 `<data>/state/platforms/<account>/nio/` 后旧消息不可解、
  其他客户端若只给「已验证设备」发密钥则可能读不到。完整的设备验证 UI / 密钥备份留 v1.x。
- **自动进房（2026-11-13 定：默认关）**：账号级 `auto_join = false`。默认不自动接受邀请，由管理员在
  Element 等客户端里手动进房；打开后收到邀请即接受，但**白名单仍只决定消息是否进上下文**，
  不影响是否进房。以后再加「只接受白名单用户邀请」一档。
- **多账号**：全局配置**支持同一平台多个账号**（如两个 Matrix 账号），每个账号有 id、名称、开关、状态；
  连接状态实时显示（`/sync` 是否在跑、最后一次成功同步时间），失败记日志并指数退避重试；
  homeserver 返回 `429` 时按 `Retry-After` 头等待（Matrix spec v1.10+；`retry_after_ms` 字段已废弃）。
  消息平台页面：卡片网格（图标 + 状态 + 名称 + 设置 + 开关）+ 顶部「刷新 / 新建」
  （草图见 `docs/process/assets/webui-2026-11-01/message-platforms.jpg`）。
- **重连与续传（2026-11-20 定）**：`matrix-nio` 的 `sync_forever` 遇异常直接退出循环，**Aris 自己负责重连**。
  错误分三类：① **可重连**（`ClientConnectionError` / `TimeoutError` / HTTP 5xx / 429）→ 退避后重连；
  ② **需重登**（HTTP 401 + `errcode == "M_UNKNOWN_TOKEN"`）→ 用已存密码重新 login、**沿用 `device_id`**，
  重登失败（密码错 / 账号被封）转入③；③ **不可恢复**（密码错、账号被封、homeserver 地址错、SSL 证书错、
  其他 4xx）→ **停止重连**，记 error，WebUI 标「需人工处理」。
- **退避曲线**：`min(2^n, 60)` 秒、±20% 抖动（沿用 §4.27 ①）；可恢复错误**无限重试**，
  连续失败 ≥ 10 次时封顶提高到 **300 秒**；成功一次后重置计数；429 优先用服务端 `Retry-After`。
- **续传**：每次 `/sync` 响应的 `next_batch` 持久化到 `<data>/state/platforms/<account>/matrix.json`；
  断线重连带同一 `since` 续传；timeline 标 `limited: true` 时继续用新 `next_batch` 翻页直到 `limited: false`。
  `since` token 没有过期概念；`M_BAD_PAGINATION` 表示参数非法 → **丢弃当前 `since`，重新做一次全量同步**。
- **去重**：平台层按 `event_id` 去重（Matrix 全局唯一），`INSERT ... ON CONFLICT DO NOTHING`；
  去重发生在 `platforms/adapters/matrix/sync.py`，不是 chat 层；去重记录保留在数据库里，不做 LRU 淘汰。
- **出站队列**：发送失败的消息进入持久化待发送队列 `<data>/state/platforms/<account>/outbox.jsonl`；
  每条带客户端生成的 `txnId`（幂等键）、`room_id`、`content`、`enqueued_at`、`attempts`；
  重连成功后按 FIFO 重发，`attempts` 递增；**超过 3 次失败标记为 `failed`，不再自动重发**；
  发送成功后才从队列删除。入站不需要离线队列——`since` 续传已覆盖断线期间的所有入站事件。
- **部分启动（2026-11-20 定）**：账号级隔离——每个账号有独立的 `/sync` 任务、状态机、退避计数器与
  出站队列；一个账号进入「不可恢复」只停该账号，其余账号照常运行。按 `[[accounts]]` 声明顺序逐个
  启动，某个账号启动失败**不阻塞后续账号**。`serve` 的 `platforms` 步骤是 **optional**：即使全部账号
  失败，`aris serve` 仍继续起 WebUI，只是消息平台不可用（SERVE.md §5）。**serve 只调用
  `platforms.start` / `platforms.stop`**，不持有账号状态、不做重连逻辑，也不被 platforms 反向依赖。
- **状态上报（2026-11-20 定，按设计图）**：每个账号一个状态机，六档；WebUI 卡片同时显示**圆点 +
  文字标签**（只有颜色没人看得懂），右侧跟附加信息：

  | 状态 | 圆点 | 文字标签 | 附加信息 |
  |---|---|---|---|
  | `connected` | 绿 | 已连接 | 最后同步时间 |
  | `connecting` | 黄 | 连接中 | — |
  | `reconnecting` | 黄 | 重连中 | 下次重试倒计时 |
  | `reauth_required` | 橙 | 需重登 | 点击跳设置页 |
  | `failed` | 红 | 已断开 | 一行错误摘要 |
  | `disabled` | 灰 | 已停用 | — |

  - 状态存在 `platforms` 的账号状态机里，变更时写 `<data>/state/platforms/<account>/matrix.json`
    （`status` / `last_sync_at` / `last_error` / `retry_count`）；该文件属可重建层，写失败**只记
    warning、不阻断连接**（§4.27 ⑤）。
  - WebUI 经总线服务 `platforms.status` 读取（**不是 `serve.status`**，serve 不对外提供查询接口）；
    `aris status` 聚合时包含各账号连接状态。
- **优雅停机（2026-11-20 定）**：`serve` 收到 Ctrl-C → 调 `platforms.stop`；manager 对每个账号调
  `client.stop_sync_forever()`（nio 协作式退出，当前 `/sync` 循环结束后退出），等待最多 **10 秒**，
  超时再 `task.cancel()` 强制取消。停机前先停入站、再 flush 出站队列（能发就发，发不出去留在
  `outbox.jsonl` 等下次启动），最后关闭 `aiohttp.ClientSession` 与 nio crypto store（若开 E2EE）。
  **等待逻辑在 `platforms.stop` 内部**，serve 不持有任务引用、不做收尾细节；二次 Ctrl-C 仍走
  SERVE.md 的强制退出（130）。
- **适配器目录结构（2026-11-13 定）**：平台抽象层在 `src/aris/platforms/`，协议实现统一收进
  `adapters/` 子目录——顶层只放平台无关的东西，避免 `matrix/` 与 `manager.py` 这类核心文件混在一起：

  ```text
  src/aris/platforms/
  ├── __init__.py          # 定义 / re-export；register() 里 provide 服务、登记 ai_tools
  ├── contract.py          # ChatRef / Inbound / Outbound / SendResult / Adapter 协议
  ├── registry.py          # type → 工厂，惰性 import（没启用 Matrix 就不 import nio）
  ├── manager.py           # 账号生命周期、状态机、重连退避、串行入站队列
  ├── aliases.py           # AliasBook：生成 / 清洗 / 去重 / 解析（平台无关）
  ├── config.py            # platforms.toml 解析 + 校验（含别名唯一性）
  ├── state.py             # <data>/state/platforms/<account>/ 读写
  ├── tools.py             # send_message 的 ToolSpec
  └── adapters/
      ├── matrix/
      │   ├── __init__.py  # ADAPTER = MatrixAdapter
      │   ├── adapter.py   # 实现 contract.Adapter
      │   ├── auth.py      # 密码 / token / device_id 策略
      │   ├── sync.py      # /sync 循环、since、event_id 去重、首次同步
      │   ├── send.py      # txnId、分段、回复、mention
      │   ├── media.py     # mxc 上传 / 下载
      │   ├── naming.py    # 房间 / 用户 → 原始候选名
      │   ├── events.py    # nio 事件 → contract（唯一 import nio 事件的地方）
      │   └── e2ee.py      # 可选：store 路径、设备验证提示
      └── …                # 以后加协议时按同一契约新建子目录（v1 只有 matrix）
  ```

  - **`nio` 类型不越界**：`MatrixRoom` / `RoomMessage` 等只出现在 `adapters/matrix/`，出包一律转成
    `contract.py` 的类型。
  - **协议无关的逻辑全在顶层**：白名单、门控、别名、串行排队、重连属于 manager，换协议不用重写。
  - **加一个平台 = 加一个 `adapters/<name>/` + `registry.py` 一行**，不改 manager、不改 `serve`。
  - **模块开关**：`platforms` 是第 8 个可开关模块，`depends_on=("behavior",)`、`services=("platforms.",)`，
    serve 加 `platforms` 步骤；连接跑在后台 owner 线程的 asyncio loop 上（同 `mcp` 模式），不阻塞 WebUI。
  - **状态落点**：`<data>/state/platforms/<account>/matrix.json`（`since`、`device_id`、最后同步时间）；
    E2EE 的 store 在同目录 `nio/` 下，**删掉即解不开旧加密消息**，备份说明里要写。
  - **入站 / 出站走总线**：入站 `core.call("chat.submit", inbound)`（`chat` 提供，内部串行排队）；
    **平台来源的出站一律经 `send_message` 工具**（拒答 = 不调用；工具内部再 `core.call("platforms.send", ...)`）；
    WebChat / TUI 回复 = 流式文本直出，不走工具（2026-12-03 定）。
    不用总线事件——无订阅者时静默丢弃，入站丢一条就是真丢了。
  - **角色绑定**：`[[accounts]]` 写 `cid`，`character.toml` 的 `platform_ids` 反向记录账号 id，
    两侧双向校验；任一方向缺失 = 该账号不启动并记 error，**不静默改绑**（§4.8）。
