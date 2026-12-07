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

- WebChat 完整消息流、工具组、`Do something`、`QueueDock`、Stop/Send 完整交互（S11）。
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
| T2 | 图片预处理与发送投影 | `src/aris/chat/content.py`（新：预处理 / 投影 / 转述调用）、`src/aris/seed/config/multimodal.toml`（新）、`src/aris/chat/conf.py`（嵌套解析）、`src/aris/infra/profile.py`（登记随档） | 预处理产物符合尺寸/体积/格式规则；`send_original` 两态覆盖（原图直发 / 预览）与转述输入跟随；投影不改历史；转述默认关、缓存命中、失败降级占位 |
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
- **`chat.queue.status`（队列积压状态）→ 随 S11 落地**：消费方是 WebChat QueueDock（开发者草图确认**无数字显示**，只有待发条目预览 + 删除 + 停止并发送）；S6 队列内部保留必要状态字段即可。
- **`aris chat reindex` 完整版 → 随 S6 T8 落地（2026-12-03 拍板）**：① 正向重放（JSONL→PG，按 `(session_id, seq)` 幂等重建）；② 反向补写（JSONL 损坏/落后时以 PG 为准补 JSONL；从 PG 只能补紧凑字段，工具参数/结果不可恢复）；③ 逐行损坏检测（坏行跳过 + warning + 计数）。**不引入 `command` 事件**（会话名已取消，§8.4a）；可恢复面 = 正文 / blocks / 思考链两列 / compact 水位线 / tools 名与成败 / 来源集合 / 起止时间与轮次计数；**不可恢复** = `/#new-s` 后未产生任何轮次即崩溃的空会话（留档中不存在），属可接受边界。

### 8.9 入站缓冲与攒批器 —— 已定（2026-12-03 定稿）

- **缺口已补**：plan §4.4「入站待处理缓冲」（`buffer_scope`（默认 `per_chat`）/`batch_window`（默认 1.5 s）/`batch_max_messages`（默认 8）/`batch_max_tokens`（默认 4000）+ 公平性 + 有效 token 上限公式）是 chat 侧职责，**攒批器本体随本批 T5/T6 落地**（缓冲 / 封批 / FIFO / 溢出合成）；封批后「启动一轮」的执行钩子在 S6 走**现有引擎路径**（TUI 兼容所需，§8.7），S7 重构时换新引擎。S6 的 `chat.submit` 仍只入队不调模型，与 §8.5 不冲突。
- **设计意图（开发者 2026-12-03 定音）**：攒批器**本意 = 防「上一条未输出完毕、下一条已经进来」**——输出进行中的输入进缓冲排队，不打断、不丢；**密集消息合并减少请求数与成本是顺带作用**。空闲输入不应陪跑窗口（纠正原 §4.4「空闲时静默窗口到才发车」的本末倒置）。
- **定稿状态机**：
  1. **空闲且该来源缓冲空** → 消息到达**立即封批发车**，零等待；
  2. **轮次执行中** → 消息进缓冲，不打断不丢；窗口（静默 `batch_window` / 上限 `batch_max`）在轮次执行期间**并行计时**封批，封批后 FIFO 排队，当前轮结束后处理；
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

