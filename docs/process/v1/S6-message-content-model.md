# S6 消息内容模型

> 状态：已完成（2026-12-04，T1–T9 全部落地；拍板项与执行口径见 §8）
> 契约：`docs/process/v1.0.0-plan.md` §4.3.1（思考链）、§3.9（工具结果边界，S7 落地，本批只留存储位）、§4.3（内容块/图片投影/全模态范围）、§4.4（入站契约/队列背压/会话状态机/控制项/时间感知/存储分层）、§4.24（`/#new-s` 与会话轮换）、§5.1（S6 批次）
> 代码入口：`src/aris/chat/`、`src/aris/core/llm/message.py`、`src/aris/store/migrate.py`（复用迁移机制）、`src/aris/seed/config/chat.toml`
> 事实查看：`aris services list`、`aris config show chat`、`aris db status`、`bash scripts/check.sh`

## 1. 一句话

把消息从“纯文本字符串 + 内存历史”升级为**可存可读的内容块模型**：文本真值在 `content` 列、资源（图片/音频/文件）进 `blocks`
结构化存储（§8.2 定稿），发送给模型走投影；落地 `chat_sessions/chat_messages` 两张表、思考链两列、
`active|closed` 会话状态机、入站缓冲与串行队列、入口背压与时间感知注入。旧聊天日志不迁移（§8.1）。
S6 只做地基，不做 WebChat 完整渲染、记忆抽取、Matrix 平台适配或 LLM 连接重构。

## 2. 出口条件（DoD）

| # | 验收 | 判据 |
|---|---|---|
| 1 | 图片 + 文本 + thinking 可存可读 | `content` 正文与资源块（图片/音频/文件/未知）可序列化入库并读回；图片块随会话历史加载；`reasoning_content` / `reasoning_blocks` 两列可写入、可读取 |
| 2 | 思考链不参与检索 | 任何检索/摘要输入/上下文正文组装路径不得把两列思考链当正文；本批新增代码与测试显式覆盖该约束 |
| 3 | 新 schema 为唯一写入路径 | chat 迁移框架就绪，空库可初始化新 schema；v1.0.0 之前不保证 chat 历史可迁移，旧 `<data>/logs/YYYY-MM-DD/chat.log` 直接废弃、不导入、不做迁移脚本；迁移幂等、失败不留半截 schema |
| 4 | 每 `cid` 只有一个 `active` | `chat_sessions` 用部分唯一索引强制 `UNIQUE(cid) WHERE status='active'`；空闲轮换与 `/#new-s` 在事务内切换；执行时解析当前 `active` |
| 5 | 控制项改会话状态且不进历史 | `/#new-s`、`/#new`、`/#model` 作为控制项入该 `cid` 串行队列，先冲刷待生成批次、独立执行；控制项不写 `chat_messages`、不进历史页（`/#name` 已取消，无会话名） |
| 6 | 时间感知按间隔补时间、不进历史 | `time_awareness_enabled` 开启且超过刷新间隔时，在下一轮请求末条 user 消息前插入 `[当前时间 ...]`；只进请求副本，不写入 `chat_messages`/JSONL 历史 |
| 7 | 回归干净 | `bash scripts/check.sh` 全绿；`uv run aris serve --dry-run` 通过；涉及 PG 的 S6 测试在 PG 可用时通过 |

## 3. 范围

### 3.1 本批做

- 内容块 schema（§8.2 定稿）：`blocks` = 有序资源块数组（Image / Audio / File / Unknown 兜底），**不含 text 块**（文本真值在 `content` 列）；保留 `type` 扩展位；v1 不做视频内容块、不做实时视频。
- 图片原样落库：内容块 + `<data>/` 文件；发送给模型只是投影，不改历史。
- 图片发送投影：按当前模型 `图形理解` 能力决定原生发图 / 转述 / 占位；转述默认关，失败退回占位并记日志，不阻断对话。
- 图片预处理：发送前生成预览，原始文件不动；最长边 1280、不放大；编码后严格小于 512 KiB；自动修正方向；透明通道 PNG；GIF/动图均匀抽 9 帧拼 3×3；重编码剥离无用元数据；**预览按需生成、按内容 hash 缓存**（与转述缓存同思路，不逐轮重算）。
- **图片发送模式（2026-12-03 定）**：`multimodal.toml [image] send_original`（默认 `false`）——`false` = 发送预处理后的预览；`true` = **原图直发**（跳过缩放 / 重编码 / 抽帧 / 剥元数据 / EXIF 转向，原字节直发，质量优先；代价是更大的请求体与视觉 token）。转述输入跟随同一模式。多图原图可能超提供方请求体上限，提供方报错走正常错误路径，**不做自动回落**（实测后再议请求级预算）。
- 会话/消息表：`chat_sessions` + `chat_messages`；`status active|closed`；每 `cid` 唯一 active；`seq` 单调递增；compact 行带 `covers_upto_seq`。
- 思考链两列：`reasoning_content` / `reasoning_blocks`；存储与读取允许；检索/摘要输入禁止。
- 入站契约：`chat.submit(inbound) -> SubmitResult(accepted, reason, batch_id)`，同步只入队、不调模型。
- 入口背压：`queue_max_messages` 默认 200；超限丢最旧，保留 160 字预览最多 50 条；封批合成 `[系统·排队溢出] ...`；warning + 审计只记条数；不阻塞平台 sync、不拒新消息。
- 控制项队列：控制项与普通消息按发送顺序进入同一 `cid` 串行队列；控制项先冲刷待生成批次、独立执行；只读命令平台直接答，不进该队列语义。
- 入站缓冲与攒批（§8.9）：缓冲 / 封批 / FIFO 公平性 / 溢出合成随本批落地；`buffer_scope`/`batch_window`/`batch_max_messages`/`batch_max_tokens` 进 `chat.toml`；**空闲且缓冲空 = 消息到达立即发车**；轮次执行中进缓冲排队（攒批本意），密集合并省钱为顺带作用。
- 时间感知注入：`time_awareness_enabled` 默认 false、`time_awareness_refresh_minutes` 默认 30、`time_awareness_show_timezone` 默认 false；注入只进请求副本。
- JSONL/PG 边界：PG 为物化结果；JSONL 为留档；每轮结束写一次，先 JSONL 后提交 PG；流式增量不落盘；不做轮首写 user。**落库失败语义（§4.27⑩）**：JSONL 写失败 = warning、继续写 PG、轮次照常；PG 写失败 = 同事务重试一次，仍失败**本轮作废**（回复不进内存上下文 + 向来源发系统提示「本轮未保存」+ 记 error，不发报错文案四态）；下一轮从 PG 重建。落库一律同步，`commit` 成功才返回，不做「正在写」回执。
- 旧数据迁移：无——旧 loguru `<data>/logs/YYYY-MM-DD/chat.log` 直接废弃、不导入、不做迁移脚本（§8.1 已定）；新 schema 为唯一写入路径。
- **`aris chat reindex` 完整版（§8.8）**：JSONL→PG 正向重放（按 `(session_id, seq)` 幂等重建两表）+ PG→JSONL 反向补写（JSONL 损坏/落后时以 PG 为准）+ 逐行损坏检测（坏行跳过计数 + warning）；CLI 子命令需持 `instance.lock`，serve 运行时拒绝执行。

### 3.2 本批不做

- WebChat 完整消息流、工具组、`Do something`、`QueueDock`、Stop/Send 完整交互（S12）。
- 记忆抽取、`memory_chunks`、`chat.history.read` 的记忆消费方（S10；`MEMORY.md` 修改需开发者批准）。
- Matrix/平台适配、alias、门控、sync（S9）。
- LLM 连接重构、fallback、eager、工具循环（S7）。
- 独立 STT/TTS、视频内容块、双工（v1.0 不做）。
- 后台调度器、空闲锁、维护重试表。
- 群聊历史查询工具（v1.x，plan §4.22）。

## 4. 契约摘录（实现必须遵守）

### 4.1 内容块与投影

- 图片始终原样落库（内容块 + `<data>/` 文件）；发送给模型只是投影，不改历史。
- 模型支持图形理解则原生发图；不支持则按 `image_caption.enabled` 转述或降级 `[图片]` 占位；界面提示“当前模型看不到图”属于 UI 表达，本批只保留数据/投影能力。
- `multimodal.toml` 随档：`image_caption.enabled` 默认关；`provider/model/prompt` 可配；转述结果按图片内容 hash 缓存；转述失败退回占位 + 记日志，不阻断对话。
- 预处理默认值：最长边 1280、不放大；编码后严格小于 512 KiB；自动修正方向；透明 PNG；GIF/动图均匀抽 9 帧拼 3×3；重编码剥无用元数据；预览按需生成 + hash 缓存。
- 图片发送模式：`[image] send_original`（默认 false）——false = 发预览；true = 原图直发（全跳预处理）；转述输入跟随同一模式；无自动回落。
- 音频 v1 走内容块/能力适配，不做独立 STT/TTS；视频不做。

### 4.2 会话与消息存储

- `chat_sessions`：`cid`、`session_id`、覆盖的平台与聊天集合、起始/最后活跃时间、计数、状态 `active|closed`（**不设标题**：单一会话是时间切片，无命名需求，§8.4a）。每个 `cid` 最多一个 `active`，部分唯一索引强制。
- `chat_messages`：`cid`、`session_id`、`seq`（会话内单调递增，与 `session_id` 组成主键）、`kind`（`user/assistant/system/compact`）、`speaker`、`sender_label`、`source`、`content`（含段头）、`blocks`、`tools`（仅 assistant，`[{name, ok}]`）、`occurred_at`、`covers_upto_seq`（仅 compact）。
- 思考链两列：`reasoning_content` / `reasoning_blocks`。两列都不参与检索。
- compact 是 `chat_messages` 中 `kind=compact` 的行，自带 `covers_upto_seq`；组装上下文 = 最后一条 compact 行 + `seq > covers_upto_seq` 的消息；旧 compact 保留但只有最新参与组装。
- PG 不做事件表、不做 fold；JSONL 是留档，PG 是可重建物化结果。
- JSONL 每轮结束写一次，先 JSONL 后提交 PG；一行一个事件（`turn_start/user/assistant/tool_call/tool_result/compact/turn_end`）；流式增量不落盘；不做轮首写 user。

### 4.3 入站、背压、状态机、控制项

- `chat.submit(inbound) -> SubmitResult(accepted, reason, batch_id)`：同步只入队、不调模型。
- 入参至少含 `cid/account_id/platform/chat_id/chat_type/chat_label/sender_id/sender_label/event_id/内容块/occurred_at/trigger`；`trigger` 含 `direct/mention/slash/probability/decision`，会改会话状态的命令不走此 trigger。
- `queue_max_messages` 默认 200。超限丢最旧并保留 160 字预览（最多 50 条），封批合成 `[系统·排队溢出] ...` 系统块；warning + 审计只记条数，不记正文；不阻塞平台 sync、不拒新消息。
- `active|closed` 状态机：空闲轮换与 `/#new-s` 在一个事务内完成“旧 active -> closed + 新 active”；旧会话只读、可查、不删。
- 轮次执行时解析当前 `active`，不在入队时绑定；显式 `session_id` 且已非 active 返回 `session_stale`。
- `active` 行丢失时为该 `cid` 自动新建 active，记 error，本轮照常，不发报错文案。
- 历史页不允许删除当前会话；删除等价清空走 `/#new-s`。
- 控制项：`/#new-s`、`/#new`、`/#model` 进该 `cid` 串行队列，先冲刷当前待生成批次、自己独立执行；只读命令 `/#help`、`/#sid`、`/#stats` 平台直接答。控制项与普通消息先后 = 用户发送顺序。命令不进历史。

### 4.4 时间感知

- `chat.toml`：`time_awareness_enabled` 默认 false、`time_awareness_refresh_minutes` 默认 30、`time_awareness_show_timezone` 默认 false。
- 开启后，若最近一次“知道当前时间”超过 `refresh_minutes`，在下一轮请求末条 user 消息最前插入 `[当前时间 YYYY-MM-DD HH:MM 周X]`，`show_timezone=true` 时补 ` UTC±HH:MM`。
- “知道当前时间”来源：`get_current_time` 工具成功返回、`time_gap_minutes` 插入的 `[当前时间 … 周X]`、本注入自身；记忆块历史时间戳不算。
- 注入只进请求副本，不进历史；放在记忆块之前，system 保持静态；新会话/重启后视为不知道时间，首轮补一次。

## 5. 任务拆分

| ID | 任务 | 主要落点 | 验收 |
|---|---|---|---|
| T0 | 拆分并维护 S6 施工文档 | `docs/process/v1/S6-message-content-model.md` | 范围/非目标/验收/风险与本计划一致；实现前先更新文档 |
| T1 | 内容块模型与规范化 | `src/aris/core/llm/content.py`（新，正典类型 + 序列化；core 不得 import 业务模块，chat 引用它）、`src/aris/core/llm/message.py`（加 `blocks` 字段）、相关测试 | 文本占位与图片/音频/文件/未知块可构造、序列化、校验、roundtrip；未知 type = UnknownBlock 原样保留 + 投影占位（§8.2 已定） |
| T2 | 图片预处理与发送投影 | `src/aris/chat/content.py`（新：预处理 / 投影 / 转述调用）、`src/aris/seed/config/multimodal.toml`（新）、`src/aris/chat/conf.py`（嵌套解析）、`config_registry` 登记 | 预处理产物符合尺寸/体积/格式规则；`send_original` 两态覆盖（原图直发 / 预览）与转述输入跟随；投影不改历史；转述默认关、缓存命中、失败降级占位 |
| T3 | chat 迁移与 schema | `src/aris/chat/migrations.py`（新）、`src/aris/chat/__init__.py`（import 即登记）、`src/aris/serve/__init__.py`（assemble 显式 import chat）、`tests/test_import_boundaries.py`（放行 chat→store.migrate 迁移登记） | `chat_sessions/chat_messages` 迁移可应用；部分唯一索引生效；迁移幂等 |
| T4 | 会话状态机 | `src/aris/chat/session.py`、`src/aris/chat/history.py`（新，按需） | 每 cid 单 active；轮换/`/#new-s` 事务切换；执行时解析 active；`session_stale`；active 丢失自动恢复 |
| T5 | 控制项队列、入站契约与攒批器 | `src/aris/chat/submit.py`（新）、`src/aris/chat/queue.py`（新）、`src/aris/chat/commands.py`、`src/aris/seed/config/chat.toml` | `chat.submit` 同步入队；攒批状态机（空闲空缓冲即时发车 / 执行中缓冲排队 / 轮末先清已封批）；控制项冲刷待生成批次；命令不进历史；顺序与发送顺序一致 |
| T6 | 入口背压 | `src/aris/chat/queue.py`、`src/aris/chat/conf.py`、`src/aris/seed/config/chat.toml` | 超限丢最旧；160 字预览最多 50 条；封批插入系统溢出块；审计只记条数 |
| T7 | 时间感知注入 | `src/aris/chat/session.py` 或独立 helper、`src/aris/chat/conf.py`、`src/aris/seed/config/chat.toml` | 只进请求副本；超过刷新阈值才补；三种“知道时间”来源刷新计时；system 静态 |
| T8 | JSONL/PG 双写（无旧数据迁移，§8.1） | `src/aris/chat/history.py`、`src/aris/chat/session.py` | 每轮结束先 JSONL 后 PG；无轮首 user；JSONL 失败继续、PG 失败同事务重试一次后本轮作废 + 系统提示「本轮未保存」（§4.27⑩）；落库同步 commit 成功才返回；reindex 完整版：正向重放 + 反向补写 + 损坏检测，幂等可重跑，持锁运行 |
| T9 | 测试、契约同步与验收 | `tests/test_chat_*.py`、必要的 `docs/forAiDoc/CONFIG.md` 指针更新、`PROGRESS.md`/`todolist.md` 同步 | 覆盖 DoD；`check.sh` 全绿；`serve --dry-run` 通过 |

## 6. 目录结构（预案）

```text
docs/process/v1/
  S6-message-content-model.md        # 本文

src/aris/chat/
  __init__.py                        # 注册 chat 迁移/服务；导出必要入口
  conf.py                            # S6 配置项：queue_max_messages/time_awareness_* 等
  session.py                         # 会话状态机、执行时绑定 active、请求组装
  commands.py                        # 控制项/只读命令分流
  content.py                         # 新增：预处理 / 发送投影 / JSONB 序列化（块类型在 core/llm/content.py）
  history.py                         # 新增：JSONL/PG 写入、读取、重建边界
  migrations.py                      # 新增：chat_sessions/chat_messages
  queue.py                           # 新增：串行队列、控制项冲刷、背压
  submit.py                          # 新增：chat.submit 入站契约

src/aris/core/llm/
  content.py                         # 新增：内容块正典类型 + 序列化（纯类型无 I/O；core 不 import 业务模块）
  message.py                         # 扩展：Message.blocks；reasoning 承载不变

src/aris/seed/config/
  chat.toml                          # 补 S6 键默认值
  multimodal.toml                    # 新增：图片转述/预处理配置

tests/
  test_chat_content_model.py         # 新增（T1 + T2）
  test_chat_queue.py                 # 新增（T5 + T6；含 chat.submit 契约）
  test_chat_migrations.py            # 新增（T3；真 PG）
  test_chat_history.py               # 新增（T8；真 PG）
  test_chat_time_awareness.py        # 并入 test_chat_content_model.py（时间感知用例）
```

## 7. 风险与守门

- **现有 ChatSession 是内存历史 + loguru 对话日志**：S6 需要升级到 PG 物化 + JSONL 留档，必须保持 `aris tui` 和现有 chat 流程可用，不得无确认地破坏调试入口。
- **控制项顺序**：控制项与普通消息必须遵守“用户发送顺序 = 执行顺序”；需要测试钉死。
- **时间感知污染历史**：注入文本只能进请求副本，不能写 `chat_messages`、不能写 JSONL 历史、不能改 system。
- **思考链泄漏到检索**：两列可存可读，但检索/摘要/正文组装不得使用；后续 S10/S7 接入时也要守住。
- **迁移不可改写**：chat 迁移一旦发布只追加新版本；迁移要幂等、可重跑、失败不损坏 pgdata。旧聊天日志不导入（§8.1）。
- **不要提前做 S10/S7/S9**：S6 只铺地基；`memory_chunks`、平台 alias、eager/fallback 不在本批。

## 8. 开工确认（已拍板项 + 待最终确认项）

> 施工纪律：文档没**明确**说明就停下问开发者。已拍板项（8.1–8.8）直接执行；唯一待拍板项见 8.9。

### 8.1 旧数据迁移范围 —— 已定

- **结论**：v1.0.0 之前不保证 chat 历史可迁移；旧 loguru `<data>/logs/YYYY-MM-DD/chat.log` **直接废弃，不导入**新表，不做迁移脚本。
- **DoD #3 已同步**：验收口径改为“chat 迁移框架就绪，新 schema 为唯一写入路径；旧 loguru chat.log 不导入、不保证可迁移（v1.0.0 前明确不承诺）”。

### 8.2 内容块 schema 细节 —— 已定（2026-12-03 拍板）

**调研证据（2026-12-03 重做并一手核实）**：

- **本仓现状**：`core/llm/message.py::Message.content: str | None`（纯文本），`reasoning_content` 独立字段，工具调用已归一化为 `ToolCall`；`chat/` 目前无内容块概念。
- **v1 plan（已定方向）**：§4.3「消息模型要支持内容块（文本 / 图片 / 音频等）……先定 schema 再写多模态」「图片始终原样落库（内容块 + \`<data>/\` 文件）；发送给模型只是投影，不改历史」「音频直接走内容块，v1 不接独立 STT/TTS」；§4.4 `chat_messages` 列 = `content`（含段头）/ `blocks`（图片等资源的已落盘路径）/ `tools`（仅 [{name, ok]}）/ `reasoning_content` / `reasoning_blocks`；JSONL 记全含 blocks，PG 只记紧凑字段。
- **AstrBot（`tmp/AstrBot/astrbot/core/agent/message.py`）**：`Message.content: str | list[ContentPart] | None`；`ContentPart` 按 `type` discriminator 注册（text / think / image_url / audio_url）；`ImageURLPart{url（data URI 可）, id, tool_result_index}`；思考链是 `ThinkPart` 内容块（我们改为独立两列，§4.3.1 已定，不采纳）。
- **AIRI（`tmp/airi/packages/core-agent/src/messages/types.ts`）**：turn 模型（UserTurn / AssistantTurn / rounds / toolInvocations）；`InputSegment = text(citations?) | image(url, detail?) | audio(data, format) | file(data|url|providerFileId, name?)`；协议投影在 adapter 层；未知原生内容保存并记 `projectionIssues`，不静默消失。
- **xsai（@xsai/shared-chat 0.4.3 dist 实测抓取）**：`CommonContentPart = text | image_url{url, detail?} | input_audio{data(base64), format: wav|mp3} | file{file_data|file_id, filename?}`（另有 refusal），与 OpenAI 逐字对齐。
- **LangChain v1（2025-09 内容块标准化，官方博客）**：`message.content` 保持提供方原生（str 或原生 parts），新增 `message.content_blocks` 提供**跨提供方标准化类型视图**（text+citations / reasoning / image / audio / video / file——来源统一支持 URL、base64、file id / tool calls / provider-specific tools）。双层结构（原生 + 标准化视图）与本仓「blocks 正典 + 投影」同构。
- **OpenAI Chat Completions（官方 API reference + file inputs / audio 指南）**：user content parts 四种——`{type:"text",text}`、`{type:"image_url",image_url:{url, detail?}}`、`{type:"input_audio",input_audio:{data(base64), format:"wav"|"mp3"}}`、`{type:"file",file:{file_id|file_data, filename?}}`（chat 仅 PDF）；assistant 输出 part 为 text / refusal。
- **OpenAI Responses（输入项）**：`input_text` / `input_image` / `input_audio` / `input_file`（文件类型比 chat 宽）。
- **Anthropic Messages（官方 API reference 实测抓取）**：content 为块数组，块类型 `text` / `image`（source: base64{data, media_type jpeg|png|gif|webp} | url | file）/ `document` / `tool_use` / `tool_result` / `thinking` / `redacted_thinking` / `server_tool_use` / `web_search_tool_result` / `container_upload`；system 是顶层参数不进 content。
- **Gemini（Part union：text / inlineData / fileData / functionCall / functionResponse / thought）**：背景参照；**不在 v1 \`api_format\` 目标内**（§4.2），不按它设计。

**调研结论**：

1. 「带 `type` discriminator 的块数组」是唯一收敛形态（五家全一致），与 plan §4.3 已定方向不冲突。
2. 分歧不在块形态，而在**媒体引用方式**：OpenAI / xsai / AstrBot 以 URL / data-URI 为中心；Aris 是本地优先（平台入站与 WebUI 都是先落盘 \`<data>/\` 再 submit，plan §4.4），所以正典块以**本地路径为引用**，base64 / URL 只是投影时的临时形态——有意分歧，不是遗漏。
3. **文本不进块数组**：plan §4.4 口径 `content`（含段头）+ `blocks`（资源已落盘路径）已把文本真值定在 content 列；块数组再放 text 块会造出第二文本真值。AstrBot 用 `str | list` 双形态正因为它没有独立平文真值列；我们有。

**定稿草案 v2（相对上稿修正三处）**：

`chat_messages.blocks = JSONB`，有序**资源块**数组（不含 text 块）：

```jsonc
// ImageBlock
{ "type": "image", "path": "chat/media/2026/.../x.webp", "mime": "image/webp",
  "width": 1280, "height": 720, "bytes": 483210, "sha256": "..." }

// AudioBlock
{ "type": "audio", "path": "chat/media/.../x.opus", "mime": "audio/ogg", "duration_ms": 1234 }

// FileBlock（v1 无生产方，仅定义扩展位）
{ "type": "file", "path": "chat/media/.../x.pdf", "mime": "application/pdf", "name": "报告.pdf" }

// UnknownBlock（未知 type 原样保留，前向兼容）
{ "type": "<原始 type>", "raw": { "…": "原样 JSON" } }
```

- **path 规则**：相对 \`<data>/\`（`chat/media/...`）；入站与 WebUI 都先落盘再取路径；原文件永不改。
- **与上稿差异 ①**：去掉 `file_id`——v1 无媒体注册表，path 即引用；sha256 已承担去重与转述缓存键（YAGNI）。
- **与上稿差异 ②**：去掉块内 `caption` / `transcript`——转述 / 转录按内容 hash 走外部缓存、投影时查；写进块 = 事后改历史，违背「投影不改历史」。
- **与上稿差异 ③**：blocks 不含 text 块（理由见调研结论 3）。资源呈现位置 = 投影时正文之后、按数组顺序（入站实际形态是「文本 + 附件」，无交错需求；v1.x 若需交错再加锚点，不预埋）。
- `chat_messages.content`：含段头正文，唯一文本真值（检索 / compact / 记忆抽取 / 时间感知 / TUI 显示全走它）。
- 思考链：独立 `reasoning_content` / `reasoning_blocks` 两列（§4.3.1），**不进**块数组。
- 工具调用：`Message.tool_calls` + `role=tool` 消息（现状），**不进**块数组；`chat_messages.tools` 只记 `[{name, ok}]`。
- 未知块：落库原样保留，投影降级 `[不支持的内容:<type>]` + warning，不抛异常。
- 投影映射（S7 formatter 的输入契约，本批只保证数据可用；**DeepSeek 三协议 2026-12-03 按官方文档实测核实**）：
  - `openai_chat`（POST /chat/completions）：content parts **只有 text 与 image_url 两种**（无 input_audio、无 file part）；image_url.url = http(s) URL（≤8192 字符）或 base64 data URI；格式 JPEG/PNG/GIF/WebP（**按文件内容检出，不看扩展名/MIME**）；`detail` 可选 low/high/original/auto。限制：请求体 ≤48 MiB、单图 ≤32 MiB（base64/URL）、≤600 图每请求、单边 ≤8192 px（≥15 图时 4096）。本仓预处理（<512 KiB、1280 边长）远在限制内。
  - **硬约束：assistant 消息携带图片 → DeepSeek 直接 400**（官方明文；图片只允许出现在 user/system/tool 消息）；Anthropic 格式同理（assistant 块只有 text/thinking/tool_use 等）。**投影规则：assistant 消息的 image/audio 块一律不进请求（历史照存）**。
  - `openai_responses`（POST /responses）：`input_text` + `input_image`（image_url 或 Files API file_id），图片限制同 Vision。
  - `anthropic_messages`（POST /anthropic/v1/messages，base_url=`https://api.deepseek.com/anthropic`）：user 块 = text / image（source: base64{media_type jpeg|png|gif|webp} | url | file，file 需 `anthropic-beta: files-api-2025-04-14` 头）/ document / tool_result；assistant 回放保留 thinking / tool_use 块；system 是顶层参数；`container`/`mcp_servers`/`service_tier`/`top_k` 被忽略。
  - audio：DeepSeek 三协议都**无音频内容块**（TTS/ASR 是独立 agent 服务）→ AudioBlock 投影一律占位 `[音频]`；真多模态模型（如 OpenAI gpt-audio 的 `input_audio`）按能力原生发。
  - `local`：按 worker 能力。转述开启且模型无视觉→正文拼转述文本（缓存命中优先，失败退占位）。
- **`core/llm/message.py`**：`Message` 新增 `blocks: list[ContentBlock] | None = None`；`content: str | None` 语义不变（正文投影）。`blocks is None` = 纯文本退化形（现有链路零改动）；formatter 见 blocks 则做资源投影。schema 实现落 `src/aris/chat/content.py`（dataclass + 显式 to_dict / from_dict、type 分发；测试钉 roundtrip 与非法输入）。

**已拍板（2026-12-03）**：① blocks = 资源索引（不含 text 块）；② 去除 `file_id` / `caption` / `transcript` 三字段；③ 资源呈现位置 = 正文之后、按数组顺序。**草案 v2 即 S6 定稿 schema**。

### 8.3 `Message.content` 兼容策略 —— 已定

- **开发者拍板**：按 AGENTS 重构态度，核心功能一次性做到位，不做宽容兼容；alpha 版本允许破坏性调整。
- **S6 执行口径**：`core.llm.message.Message` 直接引入内容块能力（不保留“只加可选字段、旧字符串路径长期并存”的宽容方案）。具体类型形态在 S6 实现时以 §8.2 定稿 schema 为准，允许同步修改 `formatters/transport/chat/tui/tests` 等受影响调用点；不为了兼容旧内部形状留双轨。
- **约束**：用户可见行为保持——`aris tui` 仍可对话；测试可随内部模型调整。变更范围限 S6 必需，不顺手重写无关模块。

### 8.4 `/#new` / `/#new-s` 语义 —— 已定

- **开发者拍板**：`/#new-s` 做完整；`/#new` 做空壳（没有任何操作），留给记忆批次补；并在 `v1.0.0-plan.md` 里说明。
- **S6 执行口径**：
  - `/#new-s`：完整实现。作为控制项进入该 `cid` 串行队列，先冲刷待生成批次，再执行；事务内旧 `active` -> `closed`，插入新 `active session`；命令不进历史；TUI/WebUI/平台语义对齐 plan。
  - `/#new`：S6 只做识别/入队/控制项壳，不执行任何会话状态变更、不写记忆、不做 compact、不写历史、不产生副作用；返回明确的“未实现/待记忆批次接通”结果（用户可见提示 + warning/audit）。不得静默吞掉。
- **文档动作**：在 `v1.0.0-plan.md` 补充 S6 临时边界说明（本轮同步落盘）。

### 8.4a `/#name` 取消与 `/#model` 深度 —— 已定（2026-12-03）

- **`/#name`（会话命名）取消**（2026-12-03 二次拍板，推翻本节早前「完整实现」口径）：单一会话按空闲轮换，会话是时间切片不是命名对话；历史页行不显示标题（行 = 起止时间 / 消息数 / 来源）。**不建 `chat_sessions.title` 列、不做命令**；总纲 §4.4 命令清单与 `chat_sessions` 列已同步删除。
- **`/#model`（会话级切模型）：S6 仅空壳**——与 `/#new` 同口径：识别 / 入队 / 返回明确未就绪结果（提示 + warning/audit，不静默吞掉），**不执行任何模型绑定变更**。完整实现随 S7 会话级模型绑定落地；**S7 开工时必须接手，不得遗漏**（总纲 §4.4「S6 施工边界」注有同样标记）。

### 8.5 `chat.submit` 服务注册时机 —— 已定

- **开发者拍板**：S6 提供 `chat.submit`，即使当前无生产者也要落地。
- **S6 执行口径**：`chat.register()` 中 `provide("chat.submit", ...)`；签名与 `SubmitResult` 按 plan §4.4；补单测覆盖 accepted / queue_full / unknown_cid / disabled / store_unavailable / llm_unavailable / session_stale（对齐 plan §4.4 reason 例举）。TUI 可保持兼容，但内部尽量复用同一入队路径。

### 8.6 JSONL 留档路径与格式 —— 已定（基本同意）

- **开发者拍板**：基本同意草案；补充“别忘了大会话”。
- **S6 执行口径**：
  - 路径：`<data>/chat/sessions/<session_id>/part-001.jsonl`，按 32 MiB 切 `part-002.jsonl`...
  - 配置（`chat.toml`）：`history_jsonl_enabled=true`、`history_jsonl_max_bytes=33554432`。
  - 事件 envelope：`{"ts":"...","session_id":"...","cid":"...","seq":...,"type":"turn_start|user|assistant|tool_call|tool_result|compact|turn_end","payload":{...}}`。
  - 写入：每轮结束写一次，先 JSONL 后提交 PG；流式增量不落盘；写失败只 warning，不影响对话；PG 仍是主读取源。
  - 目录首次使用创建，不强塞 `REQUIRED_DIRS`。
- **大会话说明**：plan §4.7 的“大会话”是 memory 侧按消息时间聚类的派生视图（物化在 `memory_conversations`，按需重算），**不是 chat 存储单位**。JSONL 归档单位仍是 chat `session_id`；大会话可跨多个 chat session。S6 的 JSONL 必须保留足够字段供后续 memory 重算大会话：至少 `session_id/cid/seq/ts/type/payload` 中可还原 `kind=user|assistant|system|compact`、`occurred_at`、来源/speaker 等信息；不得因为“只按 session 存 JSONL”而丢失大会话聚类所需的时间与来源事实。

### 8.7 WebUI/TUI 兼容程度 —— 已定

- **开发者拍板**：WebUI 现在不能对话；TUI 做兼容，保证能对话即可，TUI 只是调试手段。
- **S6 执行口径**：保持 `aris tui` 可对话；保留 `ChatSession` 现有公开构造参数与常用属性/方法的可用性（允许内部重构）。测试若因内部字段变化失败，可同步更新测试，但不改变用户可见 CLI/TUI 行为。WebUI chat 壳不要求本批获得对话能力。

### 8.8 读服务与 reindex 归属 —— 已定（2026-12-03）

- **S6 只 provide `chat.submit`**（§8.5）。
- **`chat.history.read`（读历史原文，含分页）→ 随 S10 落地**：消费方是记忆（MEMORY.md §9.1「存量回填经 chat.history.read 读原文」）；plan §4.4 明确该服务归 chat 在 `register()` provide，**S10 开工时必须接手，不得遗漏**。
- **`chat.queue.status`（队列积压状态）→ 随 S12 落地**：消费方是 WebChat QueueDock（开发者草图确认**无数字显示**，只有待发条目预览 + 删除 + 停止并发送）；S6 队列内部保留必要状态字段即可。
- **`aris chat reindex` 完整版 → 随 S6 T8 落地（2026-12-03 拍板）**：① 正向重放（JSONL→PG，按 `(session_id, seq)` 幂等重建）；② 反向补写（JSONL 损坏/落后时以 PG 为准补 JSONL；从 PG 只能补紧凑字段，工具参数/结果不可恢复）；③ 逐行损坏检测（坏行跳过 + warning + 计数）。**不引入 `command` 事件**（会话名已取消，§8.4a）；可恢复面 = 正文 / blocks / 思考链两列 / compact 水位线 / tools 名与成败 / 来源集合 / 起止时间与轮次计数；**不可恢复** = `/#new-s` 后未产生任何轮次即崩溃的空会话（留档中不存在），属可接受边界。

### 8.9 入站缓冲与攒批器 —— 已定（2026-12-03 定稿）

- **缺口已补**：plan §4.4「入站待处理缓冲」（`buffer_scope`（默认 `per_chat`）/`batch_window`（默认 1.5 s）/`batch_max_messages`（默认 8）/`batch_max_tokens`（默认 4000）+ 公平性 + 有效 token 上限公式）是 chat 侧职责，**攒批器本体随本批 T5/T6 落地**（缓冲 / 封批 / FIFO / 溢出合成）；封批后「启动一轮」的执行钩子在 S6 走**现有引擎路径**（TUI 兼容所需，§8.7），S7 重构时换新引擎。S6 的 `chat.submit` 仍只入队不调模型，与 §8.5 不冲突。
- **设计意图（开发者 2026-12-03 定音）**：攒批器**本意 = 防「上一条未输出完毕、下一条已经进来」**——输出进行中的输入进缓冲排队，不丢；**密集消息合并减少请求数与成本是顺带作用**。空闲输入不应陪跑窗口（纠正原 §4.4「空闲时静默窗口到才发车」的本末倒置）。是否打断当前轮由批间打断开关决定（S11.2.5：默认打断，可关）。
- **定稿状态机**：
  1. **空闲且该来源缓冲空** → 消息到达**立即封批发车**，零等待；
  2. **轮次执行中** → 消息进缓冲，不丢；窗口（静默 `batch_window` / 上限 `batch_max`）在轮次执行期间**并行计时**封批，封批后 FIFO 排队——批间打断开启时（S11.2.5）封批即请求打断当前轮（被打断轮回滚、剩余条目 FIFO 重跑），关闭时当前轮结束后处理；
  3. **轮次结束、缓冲非空** → 已封批的立即按 FIFO 处理；未封批的继续等窗口封批（保住密集合并、避免轮末碎片化）；
  4. `buffer_scope` / `batch_max_messages` / `batch_max_tokens` / 背压（`queue_max_messages` 丢最旧 + 溢出系统块）全部不变。
- **已接受的代价**：burst / 双条（间隔 < 窗口）拆成**两轮 LLM 请求**（上下文分两段）。注意**两轮请求 ≠ 两条平台消息**：平台回复经 `send_message` 工具（拒答 = 不调用、多条 = 多次调用），WebChat/TUI 为流式文本直出；且第二轮组装时第一轮回复已在历史中，不会机械重复。同会话下第二次调用的前缀基本命中上下文缓存，边际成本远小于「多一次调用」的直觉。**真正的行为代价是抢答**：第二若是对第一的修正补充，模型先基于不完整上下文答一版再补——正是 always-window 用 1.5 s 静默换掉的东西。如实测困扰再评估小宽限，v1 不加新键。
- plan §4.4「空闲时」行已同步改为即时发车（2026-12-03）。

## 9. 验证清单

```bash
# 静态与单测
bash scripts/check.sh

# serve 干跑
uv run aris serve --dry-run

# PG 相关（需先 aris db start）
uv run pytest tests/test_chat_content_model.py tests/test_chat_session_state.py tests/test_chat_queue.py tests/test_chat_time_awareness.py tests/test_chat_migrations.py -q

# 最小 smoke（按实际实现补充）
uv run aris tui --help
```

## 10. 完成后动作（S6 验收通过才做）

- 更新 `PROGRESS.md`、`todolist.md`、相关 `docs/forAiDoc/*` 契约。
- 运行 `bash scripts/check.sh`、实跑 `serve`、记录验收结果。
- 提交 feature/fix/docs 分支并 `--no-ff` 合回 `develop`。
- **停下告诉开发者**：S6 已验收，准备 push/tag；由开发者开权限后再推送 `origin` + `upstream` 并打 `alpha-v0.6.1`，发完再关权限。### §4.24 会话生命周期与提示词重建

- **`/#new` 不是清空会话**：它是「上下文到阈值时的行为」——① 事件总结写记忆 → ② compact 摘要，
  **两次调用**，与自动 compact 同一套流程，不另写逻辑（§4.21）。
- **`/#new-s`**：强制开新会话（新 `session_id`），旧会话历史保留可查；用于 skills / 工具面 /
  模型发生变化后想要干净上下文，或不想被旧摘要影响时。与 `/#new` 分开，不合并语义。
  **会话状态机（`active` / `closed`、每 `cid` 唯一 active、事务内切换、执行时绑定）见 §4.4**；
  `/#new-s` 走控制项队列，不直接写库。
- **提示词相关变更统一标脏**：skills 导入 / 删除、工具开关、每角色模型绑定、平台绑定等会改变
  system prompt 或工具面的操作，一律标 `prompt_dirty`；**下一轮请求前重建 `history[0]`**
  （人设 + 工具提示 + skills 菜单），只付一次 cache miss，不要求重启、不要求新会话。
- **工具开关的即时性**：工具定义每轮从 registry 现取，本来就立即生效；受影响的只是 system prompt
  里的工具提示 / 技能菜单，由同一条重建兜住。
- **重建失败**（如角色目录已被删除）：按「功能不可用 + error 日志」处理，不静默沿用旧 prompt。

---

### §4.3 多模态

- **输入与输出都做适配**（不是所有模型全模态）。
- 支持音频输入 / 输出的模型：直接走音频内容块；**v1 不接独立 STT / TTS**（语音链路留到语音批次）。
- 消息模型要支持内容块（文本 / 图片 / 音频等），会影响会话落库、WebChat 渲染、记忆存储；
  所以本域要在记忆落库之前完成消息模型定型。
- 提供商能力（视觉 / 音频 / 工具 / 思考）由模型元信息或用户手填决定——**能力表不在本节重复定义**，
  字段与来源见 §4.2「模型列表」（含 `图形理解` 标记）。

## 契约正文·会话与入站（自 `v1.0.0-plan.md` §4.4 后半段搬入，一字未改）

- **单会话与上下文**（关键差异：AstrBot 是**按聊天**分区会话、AIRI 也是多会话；我们是**单会话**）：
  - 「单会话」的准确含义（2026-11-13 澄清）：**同一时间切片上只有一个会话**——会话按**空闲上限**轮换
    （`chat.toml` 的 `session_idle_hours`，默认 **24**，上限 120；跨天复用是为了吃 prompt cache），
    两周记是独立的**维护上下文**（不是会话，见下方「轮末维护」）；不是「从装机到卸载只有一条历史」。
    所以段头只需覆盖当前会话窗口内的来源区分，不必为跨月前缀缓存做优化。
  - 所有平台消息进同一会话，**上下文里不放 chat_id / 平台内部 id**（随机串会破坏提示稳定性、
    吃不到 KV cache），只放人类可读的**来源段头**。
  - **段头拼进消息内容**（2026-11-13 定，取「内容即所见」的最简做法；参照 AstrBot 的 `[昵称/时间]:`，
    不学 OpenClaw 的运行时信封——它的前提是历史短、房间名稳定，我们不需要那层间接）：
    - 群聊：`[Matrix 摸鱼群 | 小明]`；私聊：`[Matrix 小明]`（平台名照旧带上）；
      群聊没有名称时退化成 `[Matrix 群 | 小明]`。
    - 前端与内部来源：`[TUI]` / `[WebUI]`（**不写说话者**——TUI 前坐的可能是普通用户，
      不是固定的「开发者」或「主人」）、`[系统·定时任务]`。
    - **群聊 / 私聊的区别由格式本身表达**（有 `|` = 群聊里谁在说），system prompt 开头固定声明
      这三条格式约定，**不额外加「群」「私聊」字样**，也不在段头里堆元数据。
  - **段头按连续段打，不逐条重复**：同一来源、同一说话者连续多条只标一次，换人或换来源才再标；
    段头写进消息内容后**不再重写**（房间改名不影响旧历史）。
    结构化来源（账号 / 聊天 / 发送者 / event_id）仍**逐条入库**，供投递、去重与审计。
  - **时间只在间隔超限时插**（2026-11-13 定）：相邻消息时间差超过阈值（`chat.toml` 的
    `time_gap_minutes`，默认 **10**，`0` = 关闭）时，在消息前单独插一行 `[当前时间 2026-11-26 14:32 周三]`（可选 ` UTC+08:00`；与「时间感知」同一格式）；不逐条带时间。
    模型因此能感知「隔了很久」与「连着说」，又不会让每条内容都变。
  - **时间感知（2026-11-26 定）**：`chat.toml` 新增 `time_awareness_enabled`（默认 **false**）、
    `time_awareness_refresh_minutes`（默认 **30**）、`time_awareness_show_timezone`（默认 **false**）。
    开启后，若**最近一次「知道当前时间」已超过 `refresh_minutes`**，在下一轮请求的末条 user 消息
    **最前面**插一行 `[当前时间 2026-11-26 21:03 周三]`（`show_timezone` 打开时补 ` UTC+08:00`）。
    「知道当前时间」的三个来源：`get_current_time` 工具成功返回、`time_gap_minutes` 插入的 `[当前时间 … 周X]`、
    本注入自身；记忆块里的历史时间戳**不算**（那是过去，不是现在）。注入只进请求副本、不进历史；
    放在记忆块之前，system 保持静态以保 KV cache。新会话 / 重启后视为「不知道时间」，首轮补一次。
    关闭时行为与现在一致；`get_current_time` 工具保留，用于精确查询。
  - **回复目标见下面的「发送工具」**：普通回复默认回本轮来源；要去别的聊天才调用工具。
  - 自己发出的消息进历史并标记来源，防止把自己当别人；`message_id` 去重防重连重发。

- **发送工具 `send_message`（2026-11-11 定）**：
  - **定位（2026-12-03 改）**：**平台来源的回复一律经本工具**——拒答 = 不调用、多发几条 = 多次调用；
    WebChat / TUI 不是消息平台，回复 = 流式文本直出，不走工具（语音链路延后 v1.x）。
  - **自主性（硬原则）**：只要目标在**白名单**内（私聊、群聊都算），角色**想给谁发就给谁发**，
    **不按发送者身份设闸门**。白名单是它生活的**世界边界**，边界之内它有自己的判断——
    它是赛博生命体，不是「主人授权才能开口」的助手。这条是项目定位的直接推论，不因安全顾虑收紧。
  - **参数**：`target`（人类可读别名）+ `text` + `quote`（布尔，默认 false）。**省略 `target` = 沿用本轮上一次发送的目标；
    本轮还没发过 = 本轮来源**。`quote = true` = 引用触发本轮的那条消息（合批时取其中的 direct / mention 触发源；
    无明确触发则忽略该参数——模型无法引用任意历史消息，上下文不含消息 id，见上「单会话与上下文」）。
  - **目标解析**：别名 → 内部 id 由平台层解析；解析失败**返回错误并列出候选别名**；
    内部 id 不进上下文、不进工具签名。
  - **别名规则（2026-11-13 定）**：格式仍是 `平台短名·名称`（如 `Matrix·摸鱼群`），**默认不拼完整 id**，
    **不加「群 / 私聊」段**。优先级：`[[chats]].name`（用户手填）＞运行时自动名。自动名候选顺序：
    群聊 `m.room.name` → `m.room.canonical_alias` → 成员名拼接（标注总人数）→ `room_id` 本地部分；
    私聊对方 displayname → user_id 本地部分 → `room_id` 本地部分。**唯一性按角色（cid）**，覆盖该角色
    绑定的所有账号；自动名撞车先补账号显示名（`Matrix·摸鱼群（小号）`），仍撞才补完整 id
    （`Matrix·摸鱼群（!abcdef:example.org）`）；用户手填的名字撞车**保存时直接报错**，不静默改名。
    用户只填后半段，平台前缀由系统加；清洗去控制字符 / 换行 / `|` / 反引号，折叠空白，上限 40 字符，
    清洗后为空回落到自动名。解析顺序：精确 → ASCII 大小写不敏感 → 唯一前缀；多处命中返回候选，
    **不做编辑距离模糊匹配**。别名只影响之后的消息，旧历史不重写（避免 prompt cache 整段失效）。
    Matrix 的初始 `/sync` 会带回已加入房间的名字，因此别名不必等收到消息才建立。
  - **目标范围**：只认**白名单内、已知的聊天**（别名由平台层维护；Matrix 重启后由初始 `/sync` 重建，
    缺失时随入站消息补齐）；
    白名单外的目标一律拒绝。
  - **上限**：每轮最多 3 条、同一目标 1 秒 1 条。这是**防工具循环失控**的工程护栏，不是行为约束；
    回复工具化后它同时是「模型分段」的条数上限。
  - **失败**：错误字符串回给模型；发送超时标「结果未知，不要重试」；日志 / 堆栈绝不进聊天。
  - **历史**：工具发出的消息追加为 assistant 条目；**跨目标才标 `[→ Matrix·B ] 正文`，同来源回复不加前缀**
    （2026-12-03 定），否则单会话里模型会忘了自己说过什么。
  - **审计**：每次跨目标发送记一条（目标 / 触发来源 / 长度），供主人事后查看——只观察，不拦截。
  - v1 只发文本；媒体与语音留 v1.x（语音走语音批次的队列）。
- **入站契约与会话执行（2026-11-13 定）**：
  - **分工**：平台层管协议（`/sync`、`event_id` 去重、媒体落盘、E2EE）、白名单、门控；
    **chat 管缓冲、串行队列、执行、历史**。TUI / WebUI / autorun 与平台走**同一个入口**，
    `buffer_scope` 这类会话级配置只写一份，不落到各适配器里。
  - **接口**：`chat.submit(inbound) -> SubmitResult(accepted, reason, batch_id)`，**同步只入队、
    不调模型**，立即返回；`reason` 例：`queue_full` / `unknown_cid` / `disabled` /
    `store_unavailable` / `llm_unavailable`。
    入参携带：`cid` / `account_id` / `platform` / `chat_id` / `chat_type` / `chat_label` /
    `sender_id` / `sender_label` / `event_id` / 内容块（图片只传已落盘路径）/ `occurred_at` / `trigger`
    （`direct` / `mention` / `slash` / `probability` / `decision`；**会改会话状态的命令不在这里**，
    见下方「命令与控制项」）。平台层不解析历史、不拼提示，`chat` 不认协议字段
    （`chat_id` 只做路由与去重键）。
  - **队列溢出（接受侧，不是发送侧）**：`chat.toml` 的 `queue_max_messages`（默认 **200**）。
    超出时**丢最旧**并保留 **160 字预览**（最多 50 条），封批时合成一条系统块
    `[系统·排队溢出] 你错过了 N 条：…` 交给模型；同时记 warning + 审计（只记条数，不记正文）。
    **不阻塞平台 `/sync`、不拒新消息**——参考 OpenClaw 的 `drop=summarize`，
    但不做它「可选 `drop=new` 拒收」那一档（活跃用户被拒的体验更差）。
  - **丢弃即丢弃**：不因为溢出补拉群聊全量历史；要看被丢的上下文，用 v1.x 的群聊历史查询工具（§4.22）。
  - **会话状态与唯一当前会话（2026-11-22 定）**：`chat_sessions.status = active | closed`；
    **每个 `cid` 最多一个 `active`**，用部分唯一索引强制（`UNIQUE (cid) WHERE status = 'active'`）。
    空闲轮换与 `/#new-s` 都是**一个事务**：旧 `active` → `closed` + 插入新 `active`；
    旧会话只读、可查、不删。轮次**执行时**再解析当前 `active`，不在入队时绑定；
    显式带 `session_id` 的调用（WebUI 重试 / 脚本）若已不是 `active` → 丢弃并返回 `session_stale`。
    `active` 行丢失（回档 / 损坏）→ 为 `cid` 自动新建一个，记 error，本轮照常，**不发报错文案**。
    历史页**不允许删除当前会话**（删除等价于清空，统一走 `/#new-s`）。
  - **命令与控制项（2026-11-22 定）**：平台只做识别 / 权限 / 限流；**会改会话状态的命令**
    （`/#new-s`、`/#new`、`/#model`）作为**控制项**进该 `cid` 的串行队列，
    先冲刷当前待生成批次、自己独立执行；只读命令（`/#help`、`/#sid`、`/#stats`）平台直接答。
    控制项与普通消息的先后 = 用户发送顺序。**命令不进历史**（`/#new-s` 也不写确认消息）。
    **`/#` 三端分治**：`/#` 本体只放通用语法与通用控制动作；TUI（调试手段）自管 `/#clear`、`/#quit`/`/#exit` 与终端帮助，消息平台自管平台帮助与入口，WebChat 自管独有 `/#`；三端互不复用 TUI 帮助。
  - **轮末维护窗口（2026-11-22 定）**：回复写完、PG 事务提交之后，在同一串行队列里同步跑
    至多一个维护任务（两周记优先；随机回忆不写库，跳过无损失）。维护不建聊天会话、
    不写 `chat_sessions`、不进历史页。**不做后台调度器、不做「空闲锁」、不加维护重试表**；
    两周记的触发与退化规则见 §4.7。
  - **chat 模块拆分**：按职责拆文件（`config` / `inbound` / `buffer` / `queue` / `turn` / `history` /
    `service` / `commands` / `tui`），TUI 只是 `service` 的一个使用方；`history` 单列是为了 S10 接记忆时
    只换实现、不动执行链路。**不引入 AstrBot 式的 stage 框架**——准入在平台层、chat 侧顺序固定。
- **上下文存储（2026-11-13 定，三层）**：
  - **① 内存上下文**：当前会话在进程内的 history（由 PG 消息按 compact 水位线组装），按**空闲上限**轮换，不额外落盘。
  - **② PG（主）**：对话正文与历史界面的读取源——WebUI / TUI 翻历史、分页、检索都读它；
    **首次写入也以 PG 事务为准**，写完才回执给上层。
  - **③ JSONL（留档 / 恢复备用）**：每个会话一组文件（`<session_id>.part-N.jsonl`），
    **按大小切分**（默认 32 MB，可配），内容比 PG 更完整（含工具调用、来源、时间戳、压缩记录）。
    它是**旁路**：写失败只记 warning、不影响对话；PG 损坏或换机时用 `aris chat reindex` 从它重建。
  - **地位要摆正**：PG 是日常读取的主，JSONL 是「出事了还找得回来」的底；不为了留档把每次小写入
    都刷一遍磁盘，也不把历史界面绑到文件读取上。
  - **PG 只两张表（2026-11-13 定）**：
    - `chat_sessions`：`cid` / `session_id` / 覆盖的平台与聊天（多来源共用一个会话时记集合）/ 起始与最后活跃时间 /
      计数（轮次、token）/ 状态（`active` / `closed`，每 `cid` 至多一个 `active`）。**不设标题**（单一会话按空闲轮换，会话是时间切片不是命名对话，2026-12-03 定）。**不存水位线**（见下）。
    - `chat_messages`：`cid` / `session_id` / `seq`（会话内单调递增，与 `session_id` 组成主键）/ `kind`
      （`user` / `assistant` / `system` / `compact`，对齐 `MessageRole`）/ `speaker` / `sender_label` /
      `source`（平台 + 账号 + 聊天）/ `content`（**含段头**，见上）/ `blocks`
      （图片等资源的已落盘路径）/ `tools`（**仅 `kind=assistant` 有值**：`[{name, ok}]`，只记工具名与成败，
      不存参数与结果——供历史界面显示「这轮用了什么工具」，完整明细只在 JSONL）/ `occurred_at` /
      `covers_upto_seq`（**仅 `kind=compact` 有值**，语义见下）。
    - **不做事件表、不做 fold**：PG 存的是物化结果，不是可重放日志——重放与恢复交给 JSONL。
      这样避免引入 dsh 那套事件词汇 / 折叠 / 恢复闭合事件，历史界面直接分页查 `chat_messages`。
  - **compact = 历史里的一条消息（2026-11-13 定）**：
    - 摘要是 `chat_messages` 里一条 `kind=compact` 的行，**自带 `covers_upto_seq`**（不是会话行上的可变水位线）。
    - 组装上下文 = **最后一条 compact 行** + `seq > covers_upto_seq` 的消息；没有 compact 行就全取。
    - 旧摘要行保留（可审计），但**只有最新那条参与组装**；滚动摘要的输入 = 上一条摘要 + 水位线之后的消息，
      与 §4.7 compact 的「滚动合并」是同一件事。
    - 历史界面照常显示全部消息，只在 compact 行处画一条分隔（被覆盖段默认折叠）。
    - 参照：Pydantic AI 把摘要存成历史里的 `CompactionPart`、Claude Code 存 `isCompactSummary` 消息、
      OpenClaw 的摘要留在 transcript 里——三家都是「摘要进入历史流」，不另存压缩表或快照副本。
  - **JSONL 写入时机（2026-11-13 定）**：**每轮结束写一次，且先 JSONL 后提交 PG**——崩溃时可能多一条尾巴
    （`reindex` 以 JSONL 为准，不丢），而不是少一条（PG 有、JSONL 没有，重建就丢）。一行一个事件
    （`turn_start` / `user` / `assistant` / `tool_call` / `tool_result` / `compact` / `turn_end`），
    该轮事件一起追加以减少小写入；**流式增量不落盘**。
    **不做轮首写 `user`**（2026-11-22 定）：崩溃就丢整轮，用户重发；平台 `event_id` 已去重，不会重复处理。
  - **两层字段差**：JSONL 记全（含工具调用、blocks、来源、时间戳、compact 的水位线），PG 只记对话正文与紧凑字段；
    两边用 `(session_id, seq)` 对齐，`aris chat reindex` 从 JSONL 重建 PG。JSONL 损坏或落后时以 PG 为准反向补写。
  - **与记忆系统的边界（2026-11-13 定）**：逐条原文**只在 `chat_messages`**；记忆库存**语义块 + 提炼物**，
    块自带正文（保证 `memory_search` 的 `raw` 通路与 lite 库自包含），`source_ref` 只是溯源指针
    （`{kind: "chat_message", id}`），**不在运行期反查 chat 表**。记忆侧需要原文时走总线服务
    `chat.history.read`（chat 在 `register()` 里 provide），不 import、不直接读别人的表；chat 缺失时
    记忆记 warning 并跳过该轮物化。推论：`memory_messages` 不再是逐条原文表，改为语义块 `memory_chunks`
    （见 `MEMORY.md` §7）；`speaker` / `kind` / `source` 这些逐条字段归 `chat_messages`。
  - **为什么不做「可变消息行 + 另存事件流」的双写**：两套真相必然漂移；三层里只有 JSONL 是留档，
    PG 是可重建的物化结果，职责不重叠。
- **借鉴 AstrBot 的交互能力**（挑有用的）：唤醒前缀、@ / 回复触发、白名单、忽略自己消息、忽略 @全体、
  回复前缀、回复带 @ / 引用、限流、内容安全检查、消息段（文本 / 图片 / @ / 引用）转换、
  断线自动重连。
- **聊天管理命令**：前缀用 **`/#`**（与 AstrBot 的 `/` 区分）；v1 计划 `/#help`、`/#stats`、
  `/#model`、`/#sid`；`/#new`（**手动 compact**）与 `/#new-s`（强制新会话）**v1 仅管理员**。
  **不做 `/#reset` / `/#stop` / `/#name`**（重置由 `/#new-s` 表达；中断由 WebChat 按钮 / 新消息顶掉，见 §4.27；会话名不做：单一会话无命名需求，2026-12-03 定）。
  命令在平台侧拦截，不进 LLM。**未命中指令表的 `/#XXX` 不是错误**——剥掉前缀后按普通消息进模型，
  等价于 @（见下面「唤醒集合与 `/#`」）。
- **管理员（仿 AstrBot）**：设置里维护 `admins_id` 列表（某消息平台某账户的 id）；WebUI 的管理员
  id 固定为 **`aris_frontend_id`**；命中即授予 admin 角色（可跑管理员命令、可改高危项）。
- **`/#new` 语义（2026-11-01 定，见 §4.21 术语澄清）**：不是清空会话，而是**主动触发一次 compact**
  （与上下文满时同一套流程：先事件总结写记忆、再做 compact 摘要），
  用于上下文没满但想主动换一段的情况。
- **S6 施工边界（已拍板）**：S6 完整实现 `/#new-s`；`/#new` 与 `/#model` 在 S6 仅做控制项识别/入队/空壳，不执行任何会话状态 / 模型绑定变更、不写记忆、不做 compact、不写历史、不产生副作用，并返回明确的未就绪结果（warning/audit，不静默吞掉）。`/#new` 完整语义待 S10/S7 接通；**`/#model` 完整实现随 S7 会话级模型绑定落地，S7 开工时必须接手，不得遗漏**。
- **TUI 命令服从平台语义（2026-11-16 定，2026-11-20 TUI 改用 `#/` 前缀）**：TUI 只是调试入口、将来可能移除，语义**以本文档为准**——
  TUI 没有 `/new`；**新会话 = `/#new-s`**（平台同名 `/#new-s`，platform 需管理员，TUI 不限 admin；
  代码 `ChatSession.new_session()`，history 清空、新 `session_id`）。平台的 `/#new` 仍是
  **手动 compact**，两套分开，语义见 §4.2 与 §4.21 术语澄清。TUI 独有的 `/#clear`（清屏）与
  `/#quit` / `/#exit` 不搬去平台；TUI 不设 `/compact`。
- **回复门控档位（参考 AstrBot active_reply）**：
  - 私聊默认全回；群聊默认「@我 / 回复我 / `/#` 前缀」才回；
  - 每个聊天可单独设模式：仅触发（默认）/ **概率回复**（0~1，可配白名单）/ **决策模型门控** / 全回；
  - 概率回复与白名单照 AstrBot 的 `active_reply` 思路；决策模型档是我们新增的低成本门控（见 §4.12）；
  - 群内全量消息持久化 + 工具查询（AstrBot 的 group_message_history）v1 **不做**：只有进会话的消息才入库，
    避免存储爆炸。
- **媒体**：v1 文本 + 图片（下载进 `<data>/`，走多模态）；语音后置；**长回复转图（t2i）不做**。
- **白名单（v1.0 做，2026-11-01 定）**：总开关 + 按账号落地；Matrix 的 id 分两类，**不混排**——
  `allow_users`（私聊对象，Matrix 用户 id `@name:server`）与 `allow_rooms`（群聊 / 房间，`!opaque:server`）。
  判定：**私聊看对方 user_id，群聊看 room_id**；两者都不在清单里的消息一律不进上下文
  （也不入历史、不入记忆）。默认**关闭**（不限制），首次接入时提示建议开启。
  用房间 id 而不是房间别名，因为别名可改、可被别人抢注。
- **平台配置结构（2026-11-11 定）**：`<data>/config/platforms.toml` 一个文件装两样东西——
  `[[accounts]]` 账号（连接参数 + 白名单 + 按聊天类型的门控默认）与顶层**平铺**的 `[[chats]]`（按聊天覆盖）：

  ```toml
  [[accounts]]
  id = "matrix-main"
  type = "matrix"
  name = "主 Matrix"
  enabled = true
  homeserver = "https://matrix.example.org"
  user_id = "@aris:example.org"
  cid = "fef3fc830e44"               # 绑定的角色；character.toml 的 platform_ids 反向记录本账号 id
  device_id = ""                     # 留空 = 首次登录由 homeserver 生成后写回；不要手填随机值
  # 密码同样只在 secrets.toml（MATRIX_MAIN_PASSWORD）；删掉该键 = 不保存密码
  e2ee = false                       # 默认关；开启前先看 §4.4 的三条限制
  auto_join = false                  # 默认不自动接受房间邀请
  offline_replay_minutes = 60        # 续传只回放最近 N 分钟；0 = 完全不回放
  offline_replay_max_per_room = 50   # 每房间每轮最多补处理多少条
  max_media_bytes = 20971520         # 入站图片上限，默认 20 MB；0 = 不限

  [accounts.whitelist]
  enabled = true
  allow_users = ["@alice:example.org"]
  allow_rooms = ["!abcdef:example.org"]   # 白名单关闭时不生效

  [accounts.gate_defaults]           # 按聊天类型的默认
  private = "always"
  group = "only_trigger"
  probability = 0.3                  # 概率档 / 决策降级用的回复概率

  [[chats]]                          # 只写覆盖；没列的走 gate_defaults.<type>
  account = "matrix-main"
  id = "!abcdef:example.org"
  type = "group"                     # group | private
  name = "摸鱼群"                     # 用户别名（最高优先级）；留空 / 全空白则用运行时自动名
  gate = "decision_batch"
  probability = 0.5                  # 可选，缺省用 gate_defaults.probability
  ```

  - **为什么平铺不嵌套**：`[[accounts.chats]]` 在 TOML 里绑定「最后一个 `[[accounts]]`」，位置敏感、
    手改容易挂错账号；平铺数组用 `account` 指归属，没有这个陷阱。
  - **白名单与门控同处一文**：它们是同一件事的两面（谁进得来 / 进来后怎么对待），且都按账号落地；
    拆成两份存储会让人找两次。
  - **未出现过的聊天可先写**：收到第一条消息才生效；**不会**因此成为发送目标——发送目标仍只来自
    平台层维护的别名表（Matrix 的初始 `/sync` 会带回已加入房间，别名通常一开始就齐）。
  - **`name` 是用户别名，不是运行时快照**：填了就以它为准（优先级最高），留空 / 全空白才用运行时自动名；
    房间改名不会覆盖用户填的值。页面显示最终别名，`id` 才是真相源。
  - **白名单优先**：私聊用户不在 `allow_users`、或群聊房间不在 `allow_rooms` 时，门控覆盖不生效，
    也无害（以后加进白名单即自动接手）。
  - 结构化配置走专用页面（账号卡 → 设置：连接 / 白名单 / 会话三块），不进通用设置页（同 `providers.toml`）。
    「会话」块**顶部**是 `gate_defaults`（私聊 / 群聊两个档位下拉 + 概率），**下面**是已知聊天表
    （别名 / 类型 / 门控 / 概率 / 白名单状态，逐行可改）——`[[chats]]` 覆盖在这里编辑，不用手改 TOML。
- **表达与克制（v1.0；2026-12-03 回复工具化）**：平台来源的回复 = 调用 `send_message`（拒答 = 不调用，
  多发 = 多次调用）；`<refuse/>` 标签退役。@ 用 `<mention>名字</mention>` 内嵌标签承载——可多次出现 =
  一次 @ 多人，发送前解析剥除、名字按房间成员解析成 user id 收进 `m.mentions`；quote 为工具参数（见上）。
  参考 `astrbot_plugin_astrbot_enhance_mode` 的四件套：表达 / 拒绝 / 忽略某人 / 记忆检索。
- **@ 与引用的开关（2026-11-22 定）**：`platforms.toml` 顶层 `allow_mention` / `allow_quote`（默认 `true`）。
  `true` = 由模型决定（mention 标签 / quote 参数）；`false` = 一律不带。**不做「强制每条都带」这一档**——一轮回复可能
  对应一批入站消息，没有唯一的「发送者」可 @，也没有唯一的原消息可引用（我们是自主回复，不是一问一答）。
  `allow_mention` 只在群房间生效（私聊 @ 无意义，忽略）；`allow_quote` 两处都可用。落地：
  `m.mentions.user_ids` / `m.relates_to.m.in_reply_to`。参考 AstrBot 的 `reply_with_mention` /
  `reply_with_quote`（全局布尔、只在群聊 @、只装饰纯文本 / 图文链）。
- **群聊增强（v1.0 取这三样，源自 astrbot_enhance_mode）**：①群聊上下文注入发送者昵称 + 是否管理员标签；
  ②**输出表达**：`<mention>名字</mention>` 内嵌标签（多次 = 多人 @，发送前解析剥除）+ `quote` 工具参数
  （`<refuse/>` 已退役——不调用 `send_message` 即拒答）；③按聊天设门控档位。v1.x 再考虑图片转述、跨群记忆检索、
  Bot 侧忽略某用户（ban）。
- **门控档位（每聊天一个，2026-11-01 定；存储见上面「平台配置结构」）**：
  - `only_trigger`（默认，群聊）：只有 @我 / 回复我 / `/#` 前缀才进对话；
  - `probability`：没被唤起的消息按概率决定是否插入对话（白名单内生效）；
  - `decision_batch`（2026-11-01 定，2026-11-11 定稿参数）：**合并多条再决策**——候选消息进该聊天的
    待判队列，**最后一条之后静默 2 s** 就判（期间每来一条重新计时），或**攒满 8 条立刻判**；
    **先到先判**，没有「≥N 条才攒」「达到 N 条顺延窗口」这类中间条件。判「说」→ 整批唤醒主模型一次；
    判「不说」→ 进节流等待。原 `decision` 档已删。
    - **不做回复后冷却**（2026-11-11 定）：角色刚说完话也照常走决策，接不接由决策模型自己判断
      ——要的是活人，不是被闸门掐住的话筒。节流只当**成本保险**，不承担行为约束。
    - 与平台合并（1.5 s / 8 条，见下）**共用同一个攒批器实现，但两组独立配置**：
      一个决定「合并成一次请求」，一个决定「合并成一次判定」，语义与失败处理都不同。
  - `always`（默认，私聊）：所有消息都进对话。
- **唤醒集合与 `/#`（2026-11-13 定）**：**不新增唤醒前缀配置**——群聊触发集合就是 @ / 回复 / `/#` 三种。
  `/#XXX` 命中指令表按指令处理；**未命中就当「指定对模型说话」，等价于 @**（`/#` 剥掉后按普通消息进上下文，
  `trigger=slash`）。已知指令但无权限 → 回一句「没有权限」并拦下，**不进模型、不进历史**（避免把命令塞进对话）。
  这样不用维护一份「角色名 / 别名」唤醒词表，也不会被中文群里常见的名字误触。
- **门控判「说」后的上下文（2026-11-13 定）**：决策模型的每聊天环形缓冲（最近 20 条，重启即丢，见 §4.12）
  在概率 / 决策判「说」时，**与命中的消息一起一次性写入 `chat_messages`**（按 `event_id` 去重，
  已在历史里的不重复写），之后可被记忆抽取；一直不命中的聊天，这些消息只在内存滚动、**永不落库**。
  三种缓冲别混：① **决策环形缓冲**（只读、判定输入）；② **入站待处理缓冲**（已准入、等模型，最终必提交）；
  ③ **输出期间的输入缓冲**（排队，当前轮结束后提交）。
- **不做的选项（2026-11-11 定）**：
  - **不做「只观察 / 只看不回」模式**——她是人，不是监听器；进了白名单就是她的世界，该听见、该记住。
    世界边界由白名单决定，不额外加「只看不回」的中间态。
  - **回复风格不做结构化开关**（长短 / 分段 / 动作描写 / 助手腔）：这些归 `prompt.md`，
    有人要助手风格就自己写提示词；设置页不拆成风格档位。
- **分段回复（2026-12-03 改模型分段）**：平台回复经 `send_message`，**模型分段 = 多次调用**（每轮 3 条护栏内，
  零额外模型调用）；本地按标点切分的规则分段退役（工具架构下无可切输入）。WebChat / TUI 单流无需分段。
- **新输入与入站缓冲（2026-11-08 定，2026-11-13 补缓冲合并）**：**排队 + 攒批**；是否打断当前回复见批间打断（S11.2.5，`S11.2.5-chat-interrupt.md`）。
  - 前端（WebUI）：当前轮流式期间提交的输入进**队列**，等当前轮结束后处理；
    **不显示「已排队」文字**。**队列坞（QueueDock）= 待发预览条**（2026-11-28 按开发者草图）：
    输入框上方、**只在流式期间出现**、**不限制条数**（上限仍 `queue_max_messages`）、**只显示当前 WebChat 里、
    你本人还没被读到的待发**（**不显示 Matrix 其它人发的**）、**内容截断 + 两个动作**：
    **Delete（撤回，不发出不进历史）** + **「立即停止当前输出并发送」（强制打断 + 立刻接新消息）**；
    **编辑留 v1.x**；**不做中途 steer（注入当前轮）**——留 v1.x 再评估；**不做大面板 / 排序 / 拖拽 / 批量**。
    参考 DeepSeek harness：`transcript / queued / steering` 三种 placement，队列条目不进对话流、
    单独停靠；AstrBot 的 `FollowUpTicket` 注入当前 run 的做法 v1 不采用。
    **同一套队列**：Matrix / TUI / WebChat / autorun 都走 `chat.submit`，**不是另起一个队列**。
  - **入站待处理缓冲（所有来源共用同一套规则）**：已通过白名单 / 门控、尚未进入会话的消息进缓冲；
    同一批在**静默 `batch_window`（默认 1.5 s）**后、或达到 `batch_max_messages`（默认 8 条）/
    `batch_max_tokens`（默认 4000，估算值）时封批。
    - **模型正在输出时**：消息继续进缓冲；封批后默认请求打断当前轮（S11.2.5 批间打断，可关——关闭时等当前轮结束再按 FIFO 处理）。
      **缓冲满不会中止输出，也不会丢消息**——「满」只是封批，不是催模型停。
    - **空闲且缓冲空**：消息到达**立即开始新一轮**，不过窗口（2026-12-03 定：攒批的本意是防
      「上一条未输出完、下一条已进来」，不是让稀疏输入陪跑窗口；密集合并省钱是顺带作用）。
      轮次结束时缓冲非空：已封批的按 FIFO 处理，未封批的继续等窗口封批（保住密集合并，避免轮末碎片化）。
    - **`buffer_scope`（默认 `per_chat`）**：`per_chat` = 每个来源一份缓冲，批次只装同一聊天 /
      同一前端的消息，本轮来源唯一、投递确定；`session` = 整个会话一份缓冲，可把不同来源的消息
      合成一次请求，**本轮来源取最后一条消息的来源**，其他来源只有调用 `send_message` 才回复，
      不调用即不回。两种模式上下文都跨来源共享，区别只在「一次请求装哪些消息」。
      `session` 模式要在设置页写明「可能漏回其他来源」，这是用户显式选择的代价。
    - **公平性**：`per_chat` 下当前轮结束后取「最早等待的消息」所在的缓冲，避免一个热闹的群
      饿死其他来源。
    - **上限**：`batch_max_messages` 与 `batch_max_tokens` **至少开一个**（`0` = 关闭该项；两个都 0
      是非法配置）；另受模型硬上限约束：
      `有效 token 上限 = min(配置值, context_length − 当前提示估算 − max_tokens 预留)`。
      token 是估算（CJK 约 1 字 / token，ASCII 约 4 字符 / token，图片按 1024 token 计），
      不承诺与提供方计费口径完全一致。
    - **配置落点**：`chat.toml` 全局（`buffer_scope` / `batch_window` / `batch_max_messages` /
      `batch_max_tokens`）。`decision.toml` 里的 `batch_window` / `batch_max` 是决策模型自己的，
      **两套独立**，不要当成一套。
  - **批次与消息条目**：合并的是**请求边界**，不是消息本身——每条消息仍是独立条目，带说话者与
    来源段头；提供方要求 user / assistant 交替时，由适配层把相邻 user 合并成 content blocks。
  - **与决策模型的关系**：与 `decision_batch` 复用同一套攒批器实现，但**两组独立配置**，
    且**不依赖决策模型开启**（`decision.mode = off` 时照常攒批）。
  - 语音（v1.x）：不即时打断；当前句说完再让出话轮；并支持对方持续说话时在**句子边界主动插话**
    （Neuro-sama 最新版本的表现），作为语音 turn-taking 的设计目标。
- **主管理员账户（v1.x，不做进 v1.0）**：设置一个 Matrix 用户 id → 系统提示里注入「XXX 是你的管理员」；
  昵称撞名时额外提示「这不是你的管理员」。v1.0 只做 `admins_id` 的权限判定，不做人格化提示。
