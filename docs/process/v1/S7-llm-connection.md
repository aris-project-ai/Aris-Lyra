# S7 LLM 连接、提供商与 fallback

> 状态：已完成（2026-12-05；§8 任务清单全部落地，验收记录见 todolist #39）
>
> 施工补充（2026-12-05，开工时定）：
> - **决策适配器（T5）不延后**：随本批落地；动手前先搜并读决策协议文档（/v1/systemone、OpenAI Decisions）；
> - T1 与 T2 同批提交（新 schema 与新 engine 不可分离，否则构建中断）；
> - **用户现有 data/config/providers.toml 为旧格式：T1 落地时按新格式手工重写**（保留 deepseek 现值），不做自动迁移；
> - 三协议适配器含 S6 内容块投影（openai_chat / responses / anthropic 各自的 parts 映射；
>   DeepSeek 三协议实测细节已在 S6 §8.2 备案）；
> - 思考链回传（§4.3.1）单列 T2.6：响应驱动协议续接，接 S6 两列存储。
> 代码入口：`src/aris/core/llm/`、`src/aris/cli/`、`src/aris/chat/`
> 事实查看：`aris llm list` / `aris llm check` / `aris llm fetch`；服务清单 `aris services list`
> 上游契约：`docs/process/v1.0.0-plan.md` §3.5、§3.9、§4.2、§4.12、§4.28

## 1. 一句话

把 LLM 配置收成**一层 provider（连接）**：协议在 provider 层、引用统一 `provider/model`、
id 创建后不可改、fallback 只有顶层一条链；本地 / 决策投影到同一套 provider 抽象，
**决策模型不是 LLM，是单独一类 `decision provider`**；不是 `openai_chat`/`openai_responses`/`anthropic_messages`；不是 `default_model`/`fallback_models`；不调工具、不流式、不生成文本、不 fallback 到 LLM；
**全双工留 v1.x，各自走独立入口，不互相污染。**

## 2. 出口条件（DoD）

| # | 验收 | 判据 |
|---|---|---|
| 1 | 新 schema 可加载 | 新格式 `providers.toml` 能启动；旧键（`default_provider_order` / `transport` / `formats`）直接报配置错误并给新格式示例 |
| 2 | 引用解析稳定 | `provider/model` 按第一个 `/` 切分；model id 自身含 `/` 仍能命中；不按模型 id 全局搜索 |
| 3 | 默认模型必配 | 缺失 / 无效 / 指向非对话模型 = 配置错误；`aris llm check` 非零退出，不再取第一个可用模型 |
| 4 | fallback 时序可控 | 占位 → 可重试错误同模型同提供方再试一次 → 全局 `fallback_models` 逐条尝试 → 停在占位；已吐真实内容 / 已执行工具后不再切换 |
| 5 | 不粘滞、不竞速 | 下一次请求仍从会话模型或 `default_model` 开始；`llm.race` 服务与竞速代码删除 |
| 6 | 删除受引用保护 | provider / 模型被 `default_model`、`fallback_models`、会话、角色、`decision.model` 引用时拒绝删除并列出位置 |
| 7 | 本地投影可用 | 本地模型投影为固定 id `local` 的 provider，引用写 `local/<model>`；加载 + 推理计入本次总预算；加载失败 / busy / 预算不足跳下一条 |
| 8 | 决策隔离 | **决策模型不是 LLM，单独一类**；`decision.model = "provider/model"`，只接受决策协议族 `systemone`/`openai_decisions` + 本地 `local/<model>` decision；无 fallback 链、不 fallback 到 LLM；不调工具不流式不生成文本；失败降级到概率 / 规则 |
| 9 | 全双工不进 v1.0 | `api_format = "openai_live"` 与 `full_duplex` 能力名只保留在契约文档；加载器遇到 `openai_live` 直接报「v1.x 支持」；不建适配器 / `full_duplex.toml` / 语音入口 |
| 10 | 回归干净 | `bash scripts/check.sh` 全绿；`aris serve --dry-run` 启动检查通过 |

## 3. Schema

### 3.1 顶层

```toml
default_model = "deepseek/deepseek-flash"          # 必配；必须是对话模型
provider_order = ["deepseek", "openrouter"]        # 只影响展示顺序与 fetch 默认对象
fallback_models = ["openrouter/deepseek/deepseek-v4-pro"]
```

- `default_model`：必填、只能指向对话模型（`openai_chat` / `openai_responses` /
  `anthropic_messages` / `local` 下的 chat 模型）。
- `provider_order`：去重后决定提供商列表顺序；未列出的 provider 按文件出现顺序追加。
  **不参与 fallback**；`llm fetch` 无参数时取列表第一个。
- `fallback_models`：有序、可空；每项必须是允许模型列表里的对话模型；重复项报配置错误。

### 3.2 provider

```toml
[[providers.provider]]
id = "deepseek"                 # 创建后不可改；不能含 "/"
name = "DeepSeek"               # 可改
api_format = "openai_chat"      # 协议族，见下表
base_url = "https://api.deepseek.com"
timeout = 30                    # 单次尝试超时（秒）

  [[providers.provider.models]]
  id = "deepseek-flash"         # provider 内唯一；创建后不可改；可含 "/"
  name = "DeepSeek Flash"       # 可改
  request_name = "deepseek-flash"
  context_length = 1000000
  capabilities = ["tools", "reasoning"]
  thinking_default = false
```

`api_format` 取值：

| 值 | 模型类型 | 说明 |
|---|---|---|
| `openai_chat` | 对话 | OpenAI Chat Completions 及兼容实现 |
| `openai_responses` | 对话 | OpenAI Responses |
| `anthropic_messages` | 对话 | Anthropic Messages |
| `systemone` | 决策 | `/v1/systemone`（TypeSafe / Transformers / llama.cpp decision） |
| `openai_decisions` | 决策 | OpenAI Decisions |
| `openai_live` | 全双工（**v1.x**） | GPT-Live 事件流；v1.0 不实现，加载器拒绝 |
| `local` | 由模型决定 | `inference` 投影，**不写进配置文件** |

- 一个 provider 只有一种协议；同一 `base_url` / 密钥要多种协议就建多条 provider，
  id 各自独立（例如 `openai` 与 `openai-decisions`）。
- `base_url` 是 API 前缀（含版本段，如 `https://api.openai.com/v1`）；适配器只拼协议后缀
  （`/chat/completions` / `/models` / `/systemone` / `/decisions`），
  不硬编码版本段。
- `capabilities` 只描述模型侧能力：`tools` / `reasoning` / `vision` / `audio_in` / `audio_out`。
  主类型由 `api_format` 决定；本地模型由 manifest 的 `kind` 决定后随投影写入内存记录。
- `thinking_default` 三态：`true` / `false` / 缺省（跟随提供方）；思考档位字段见 §4.3.1，
  本批只保证新 schema 不被旧的布尔口径挡住。

### 3.3 删除字段（破坏性）

- 删除 `default_provider_order` → `provider_order`。
- 删除每 provider 的 `transport`（SDK / httpx 不再由用户选）。
- 删除每模型的 `formats` → provider 层 `api_format`。
- 删除每模型的 `fallback_models`；降级只认顶层 `fallback_models`。
- 删除 `candidates_for()` 的「同模型跨提供方自动横向」语义。
- 删除 `race_fallback` / `retry_count` 用户配置；重试固定为「可重试错误一次」。
- **不提供自动迁移**：旧配置启动即报错；`aris llm check` 打印新旧对照示例；
  `CHANGELOG` 标破坏性变更。

## 4. 引用解析与校验

```text
resolve("openrouter/deepseek/deepseek-v4-pro")
  -> provider_id = "openrouter"
  -> model_id    = "deepseek/deepseek-v4-pro"
```

- 只按**第一个** `/` 切分；provider id 不允许含 `/`，model id 允许。
- 解析失败分三类，错误信息都要带**完整引用**与可用候选：
  1. 没有 `/`；
  2. provider id 不存在；
  3. provider 存在但 model id 不在允许列表。
- 不按模型 id 全局搜索，也不猜「唯一匹配」；同名模型在不同 provider 下是不同条目。
- 加载期校验（`load_providers`）：
  - provider id 唯一、非空、不含 `/`；
  - 同 provider 内 model id 唯一、非空；
  - `api_format` 是已知枚举；
  - `default_model` 存在且是对话模型；
  - `fallback_models` 每项存在、是对话模型、无重复；
  - `provider_order` 每项存在、无重复；
  - 发现旧键直接抛 `ProviderConfigError`，不尝试兼容。
- 运行期解析失败按配置错误处理：功能不可用 + error 日志，不静默换模型。

## 5. fallback 时序

总预算沿用 `settings.toml` 的 `llm_fallback_timeout`（一次请求的总时长，含切换与本地加载）。
单次尝试超时 = `min(provider.timeout, 剩余总预算)`；本地条目的加载 + 推理都吃这份预算。

```text
起点 = 会话显式切换的模型，否则 default_model
  ↓
发请求（首字占位计时从这一刻开始，fallback 不重置）
  ↓ 可重试错误（429 / 5xx / 网络 / 超时）
同模型、同 provider 再试一次
  ↓ 仍失败 / 不可重试错误（鉴权 / 配额 / 请求非法）
按 fallback_models 顺序逐条尝试（每条同样最多两次尝试）
  ↓
链走完仍失败 / 没有链 -> 停在占位，等下一次请求
```

硬规则：

- **已吐真实内容或已执行工具后不切换**：直接进错误处理，避免重复文本与重复工具副作用。
- **空输出重试**：只回 reasoning、无 content 或空响应时，同模型重试 1 次，**不计入 fallback**。
- **不粘滞**：fallback 成功不改变下一次请求的起点，会话里不记「降级中」。
- **不竞速**：删除 `stream_deltas_race` / `llm.race` / `RACE_GRACE` / 降级后竞速恢复。
- **占位保留**：fallback 成功的回答接在占位后面；WebChat 与消息平台都不替换、不撤回。
- **关闭 SDK 内建重试**（`max_retries=0`），重试只由 engine 负责。

## 6. 删除与引用检查

删除 provider 或模型前扫描全部引用源：

| 引用源 | 位置 |
|---|---|
| 默认模型 | `providers.toml` 的 `default_model` |
| fallback 链 | `providers.toml` 的 `fallback_models` |
| 会话当前模型 | 会话存储（数据库） |
| 角色模型绑定 | `<data>/characters/<cid>/character.toml` |
| 决策模型 | `decision.toml` 的 `model` |
| 本地模型 | 同表各项；由 `inference` 删除入口执行同一套检查 |

- 任一命中 → **拒绝删除**，返回引用位置清单（文件 / 会话 / 角色）。
- 引用源读不到（例如数据库未启动）→ **fail closed**，提示先启动数据库或先解除引用；
  不做「先删了再说」。
- provider id / 模型 id 不出现在编辑接口的可写字段里；WebUI 新建后置灰，CLI 没有 `--id` 改名参数。
- `name` / `request_name` / 元信息可改；改 `request_name` 只影响请求体，不影响引用。

## 7. 投影

### 7.1 本地 provider

- `inference` 在装配时把本地模型目录投影成一个 provider：
  `id = "local"`、`name = "本地模型"`、`api_format = "local"`、无 `base_url`。
- 不写 `providers.toml`，不进 `/models` 联网列表；在提供商页**只读展示**，管理入口跳本地模型页。
- 模型引用 `local/<model>`。对话模型可进 `default_model` / `fallback_models` / 会话 / 角色；
  决策模型只进 `decision.model`；全双工模型（v1.x）v1.0 不进任何选择。
- 本地模型 manifest 的 `kind` 必须是 `chat` / `decision` / `full_duplex` 之一；
  embedding 不进 provider。

### 7.2 决策

- `decision.model = "provider/model"`，只接受 `systemone` / `openai_decisions` 与 `local` 下
  带 `decision` 能力的模型；废弃 `decision.provider_id`。
- 决策不读 `default_model` / `fallback_models`，没有自己的 fallback 链；
  失败 / 超时 / 置信度不足 → 概率 / 规则降级（§4.12）。
- v1 只做 `systemone` + `openai_decisions`；SGLang `/v1/decisions` 不进。

### 7.3 全双工（v1.0 不做）

- **v1.0 不实现**：不建 `core/llm/full_duplex/`、不建 `full_duplex.toml`、不提供语音入口；
  `openai_live` 不在用户可选 `api_format` 里，加载器遇到直接报「v1.x 支持」。
- 只保留 `full_duplex` 能力名（模型 / 本地 manifest 可声明，v1.0 没有消费方）与
  `FullDuplexAdapter` 接口文档（`v1.0.0-plan.md` §4.28），作为 v1.x 的口子。
- v1.x 重开时按当时协议重核；新增 Gemini Live / vLLM-Omni 等只加 adapter，不改核心。

## 8. 施工任务

### T1 schema 与加载器

- `src/aris/core/llm/message.py`：扩展 `ApiFormat`（七个取值，含 `local` 仅内部使用）。
- `src/aris/core/llm/config.py`：
  - `LLMProvider`：`id / name / api_format / base_url / timeout / models`
    + 运行期字段 `origin`（`config` / `local`，不序列化）；
  - `LLMModel`：`id / name / request_name / context_length / capabilities / thinking_default`；
  - `ProviderConfig`：`default_model / provider_order / fallback_models / providers`；
  - `resolve(ref)`、`chat_models()`、`decision_models()`；
  - 新校验 + 旧键拒绝。
- `src/aris/seed/config/providers.toml`：在**本批**改成新格式（seed 只影响首次启动，
  旧加载器仍可读旧文件的阶段不要提前改）；不写 `openai_live` 示例（v1.x），也不预填可计费模型。

### T2 engine 重写

- 删除 `candidates_for` / `_degraded_targets` / `_race_deltas` / `stream_deltas_race` /
  `llm.race` 服务 / 竞速常量。
- 单链执行：起点 → 重试一次 → `fallback_models` → 占位；已产出内容后不再切换。
- 首字占位、空输出重试、错误提示保留；fallback 不重置占位计时。
- 本地条目按总预算调用；`busy` / 加载失败 / 预算不足直接跳下一条。
- `thinking_default` 解析保留；思考档位按 §4.3.1 接。

### T2.5 工具循环（§3.9，2026-11-27 收口）

本批落地 §3.9 第 2/3 条 + eager；契约见 `v1.0.0-plan.md` §3.9，不在本批重复细节。要点：

- `ToolSpec` 加 `concurrency_safe`（可选，不写不可并行）/ `read_only` / `timeout_s` / `max_result_chars`；
  其余不加（不加确认 / 破坏性 / 幂等 / 任务 / 排他）。
- 统一 `ToolResult(ok/content/error_code/truncated)`；`tool_timeout_s`(120,0不限) +
  `tool_result_max_chars`(20000,0不限,None跟随全局)；per-tool `timeout_s`/`max_result_chars` 覆盖。
- **默认串行；并行实验性** `tool_call_concurrency`(1,0不限,≥2上限，`experimental`，与 `eager` 分开两项)；
  按发出顺序 + `concurrency_safe` 重叠 + **`read_only=false` 关卡** + **结果按序回填**；**写类串行**。
- **eager** `chat.toml eager`：`wait`/`native`/`auto`/`manual`（默认/原生/兼容/强兼，**默认 `native`**）；
  适配层吐统一 `tool_call_ready` + `ToolCallAssembler`；**截断/坏 JSON 不执行**；**eager 后不切 fallback**。
- `chat.toml` `eager` / `tool_call_concurrency` / `tool_timeout_s` / `tool_result_max_chars` 随本批登记进 S1 元数据 + seed；
  **已输出内容或已执行工具后不切换**（T2 / §3.9）。
- 记忆写工具随本轮**串行**；**记忆维护本身在 chat 串行队列、不加锁、不与工具并行**（`MEMORY.md`）。

### T3 管理与 CLI

- `llm list`：显示 provider id / name / `api_format` / key 状态 / 模型引用；标 `[默认]`、
  `[降级 N]`；本地 provider 标「本地」。
- `llm check`：新 schema 校验、旧键提示、引用解析、决策引用、key 缺失、
  空模型列表警告；错误非零退出。
- `llm fetch`：无参数 provider 取 `provider_order` 第一个；只对支持 `/models` 的协议拉取；
  沿用允许列表 + 缺失记录 + 写回备份；**彻底移除 models.dev**。
- `llm test` / `chat --model` / `/#model` 改用 `provider/model`；`/model` 无参展示标 `[默认]`。
- 删除入口加 §6 引用扫描；`doctor` 附 `llm check` 摘要（不改 doctor 退出码）。

### T4 决策适配器（可插空）

- `systemone` + `openai_decisions` 两个适配器，响应归一成 `{value, probabilities, confidence, score}`。
- 只由 `decision.model` 选模型；无 fallback 链；失败 / 超时降级。
- 门控、攒批与 `decision.toml` 参数仍归 S11；本批可只落适配器与选择逻辑。

### T5 全双工适配器（v1.0 不做）

- v1.0 只保证加载器拒绝 `openai_live` 并给出 v1.x 提示；不写适配器、不建 `full_duplex.toml`。
- 接口契约与能力 flags 留在 `v1.0.0-plan.md` §4.28，随 v1.x 施工。

### T6 提供商页

- 新建连接：`id` 必填且创建后锁定；`name` 可改；`api_format` 改动会影响模型解释方式，
  页面要给确认提示，不自动转换已有模型。
- 模型表：`id` 锁定；`name` / `request_name` / 上下文 / 能力可编辑；「+」从联网列表加入允许列表。
- 能力测试、缺失记录、删除引用清单；本地 provider 只读。
- 旧页面字段 `transport` / 每模型 `formats` 删除，不留隐藏兼容字段。

### T7 测试

- 加载：新格式通过；旧键 / 重复 id / 缺默认 / 无效引用 / 重复 fallback 各有用例。
- 解析：model id 含 `/`、provider id 不存在、无 `/`、跨 provider 同名模型。
- fallback：重试一次后切链、不可重试直接切、已吐内容不切、空输出重试不计链、不粘滞。
- 删除：每种引用源各一条拒绝用例；引用源不可读时 fail closed。
- 投影：`local/<model>` 可解析；本地 busy / 加载失败跳下一条；决策不进对话链。
- 全双工：`openai_live` 被加载器拒绝并提示 v1.x；代码中无 `gpt-live` 字面量。

## 9. 不在本批

- 多配置档（S4）里的 `providers.toml` 迁移：本批只认全局文件；S4 落地后按档路径读取。
- 决策门控与攒批（S11）。
- 本地双工（v1.x）。
- 官方提供商预设 / 支持列表 / models.dev。
- 旧配置自动迁移（明确不做）。
### §4.12 决策模型

- **决策模型不是 LLM，是单独一类（`decision provider`）**，不是对话模型/主模型，不是小模型兜底，不是 `openai_chat`/`openai_responses`/`anthropic_messages`，不是 `llm_error_mode`/`thinking`/`openai_live`/`full_duplex`；与 LLM 提供商**同一套基础设施但独立类型**；`api_format systemone/openai_decisions/local` + `decision.model` `provider/model`；不是 `default_model`/`fallback_models`；不参与 `memory`/`chat`。
- 问题类型：boolean / choice / score；模型返回答案上的**概率分布**，不生成文本。
- 用途：**自主回复 / 自主操作的门控**；输入组装好的上下文；**不用 LLM/小模型兜底**；成本低、延迟低。
- 输入仍是组装好的上下文；输出结构化判定。
- **协议不是聊天补全**（2026-11-20 复核）：
  - **`/v1/systemone` 已是跨实现的标准**：TypeSafe 托管 Jev、Hugging Face Transformers
    （`DecisionPipeline` / `AutoModelForDecision` / `DecisionConfig`，`transformers serve`）与
    llama.cpp（带 decision 元数据的 GGUF，`llama-server`）都讲同一套
    `state + questions → answers + probabilities`。llama.cpp 的端点**只对 decision GGUF 生效**，
    普通 chat GGUF 不行；Transformers 可用 `--decision-config` 把普通 LLM 包成提示式 decision
    pipeline，但那是模板打分、不是原生校准，**v1 不作为本地决策模型路径**。
  - **TypeSafe System One**：`POST https://api.typesafe.ai/v1/systemone`，`Authorization: Bearer`；
    体 `{ model, state, questions: { <id>: { type: noul|choice|score, instructions, criteria } } }`；
    响应 `{ model, answers: { <id>: { type, noul | choice | score, confidence, probabilities? } }, usage }`；
    另有 `GET /v1/models` 列模型；官方有 Python/JS SDK。托管模型的 `box` 类型 Aris 不用。
  - **OpenAI Decisions**：`POST https://api.openai.com/v1/decisions`，`Authorization: Bearer`；
    体 `{ model: "gpt-6-luna"（当前唯一支持）, input, questions: [{ type: predicate|choice|score, name, instructions }] }`；
    响应 `answers` 数组，按 `name` 对应；单请求最多 400 问；支持图片与 JSON 输入、prompt caching。
- **本地决策模型 = Aris 托管（2026-11-20 定）**：
  - 它是**本地模型页里的一种模型类型**（与 chat / embedding 并列），下载、加载、卸载、显存与空闲卸载
    都由 Aris 管理；**不是**「用户自己起一个 localhost server 再填 `base_url`」。用户自起的 Jev 兼容
    server 属于**外部提供商**（走 HTTP），不进本地模型页。
  - 能力标记 `decision`，跟 S5 的四层结构（model / artifact / backend / runtime）走；模型必须带
    decision 元数据（GGUF decision 头；HF `DecisionConfig` 可作识别依据）。**v1 本地运行只承诺
    llama.cpp 的 decision GGUF**；HF 原生模型要不要转 GGUF / 加后端，T10 验证后再定，不提前承诺。
    普通 chat 权重不能声明该能力（Transformers 的提示式包装不是原生校准，v1 不用）。
  - 运行时在推理 worker 内直接取决策结果，连接标记是 `local`（IPC），**不新造协议、不对用户开 HTTP 端口**；
    主进程的 `systemone` 适配器只按 provider 来源（远端 HTTP / 本地 IPC）分支。`llama-cpp-python` 是否暴露 decision 入口**未验证**
    （2026-11-20 查其仓库未见），`xllamacpp` 文档提供 `handle_systemone()`；S5 的 T10 先做绑定 spike 再定。
  - **暂不推荐模型（2026-11-20 定）**：Aris 还没在中文群聊门控样例上实测过任何开源决策模型，v1.0
    **不预置推荐清单、不写默认模型**；用户可自行添加，页面标「未验证」。候选与 benchmark 等测过再补，
  **不凭榜单写推荐**。`timeout_seconds` 默认 120 s（本地小模型冷启动实测 73.5 s、热调用 0.78 s）。
  - 没有可用本地模型时，本地 provider 不可选；已绑定的本地模型加载失败时按下面的 fallback 降级。
- **问题类型映射**（Aris 内部统一）：`bool → predicate / noul`、`Enum → choice`、`IntEnum → score`；
  适配器把各来源响应归一成 `{ value, probabilities, confidence, score }`；其余 schema 类型直接拒绝、不发请求。
- **不生成文本、不调工具、不流式、不 fallback 到 LLM**：工具循环留在生成式主模型那边；**决策 fallback 不是 chat fallback**；输出概率分布 `state + questions → answers + probabilities`.
- **模式与默认（2026-11-03 定，2026-11-20 改引用）**：`decision.mode = off | dedicated`，**默认 `off`**；
  `decision.model = "provider/model"` 只列决策协议族（`systemone` / `openai_decisions`）与本地
  `local/<model>` 下带决策能力的模型；废弃 `decision.provider_id`。决策**没有 fallback 链**，
  与对话 fallback 完全隔离；模型缺失 / 无效时按配置错误停用决策并降级到概率 / 规则。
  **不做 `main_llm` 模式**：用主模型逐条判断的成本太高，宁可降级到概率 / 规则。
- **配置落点（2026-11-11 定）**：独立 `<data>/config/decision.toml`（平铺），扁平键：
  `mode` / `model` / `timeout_seconds` / `answer_threshold` / `confidence_threshold` /
  `history_size` / `batch_window` / `batch_max` / `min_interval` / `max_per_minute` /
  `persona_max_chars`（决策 state 里人设截断字符数，默认 0 = 不截断）+
  **问题模板六键**（`gate_instructions` / `gate_criteria_true` / `gate_criteria_false` +
  `autorun_instructions` / `autorun_criteria_true` / `autorun_criteria_false`，**全局一份**；
  「说不说」的人格差异由 state 里的人设承载，不搞角色级模板）。
  设置页单开「决策模型（实验）」tab（§3.3）：`mode` 常显，其余项 `condition` 于 `mode != off`。
  与 `chat.toml` 分开——并进聊天会让那个 tab 从 6 项变 16 项，语义也混（采样 vs 门控）。
  **按聊天的门控参数**（`gate` / `probability`）不在这里，在 `platforms.toml` 的 `[[chats]]`（§4.4）。
- **v1 不做的成本 / 频率项（2026-11-11 定）**：每日主动消息总量上限、token / 费用预算
  （经济成本归提供商侧）都不在 v1；输出预算以后再说。门控自身的节流参数已在上面，不重复。
- **硬原则**：任何功能都**不得以「存在决策模型」为前提**；没有决策模型时按概率 / 规则降级，
  **只外接一个 LLM 也要能用 95% 以上功能**。
- **v1 适配面**：`dedicated` = **`systemone` 适配器** + **`openai_decisions` 适配器**；
  `systemone` 走两种连接——远端 HTTP（`api_format = "systemone"`）与本地 IPC
  （`local/<model>`，Aris 托管的本地决策模型）；SGLang `/v1/decisions` 字段形状不同，不进 v1。
- **置信度不足**：`confidence < 0.7`（可配）时按概率 / 规则降级（不做主模型复核）。
  参考实测：hosted Jev 约 200 ms/次、$20/百万次。
- **文档来源**（实现前复查）：`docs.typesafe.ai/api`、`developers.openai.com/api/docs/guides/decisions`、
  `huggingface.co/docs/transformers`（DecisionPipeline / serve）、llama.cpp server 的 `/v1/systemone` 文档；
  AG2 的 decision 实现可作字段对照参考，但**以官方文档为准**，不臆测字段。
- **门控频率（2026-11-01 定，2026-11-11 补边界）**：**不是每条消息都决策**。只在「没被唤醒、
  但处于候选状态」的消息上调用，并且做节流：同一聊天两次决策最小间隔（默认 5 s）、
  每聊天每分钟上限（默认 6 次）、只在白名单聊天里生效；已唤醒（@ / 回复 / 前缀）的消息直接进对话，不走决策。
  节流是**成本保险**，不是行为约束——不做「回复后冷却」，见 §4.4。
  **「聊天」指平台侧聊天（账号 + chat_id，即一个群 / 一个私聊窗口），不是角色单一会话（cid）**：
  同一角色的多个聊天共享一份会话历史与执行队列，但决策缓冲 / 待判队列 / 节流按聊天各存一份。
- **密集时攒批（2026-11-03 定，2026-11-11 定稿）**：消息密集时**不逐条判**，先攒一小批再一次性决策：
  **最后一条之后静默 2 s** 就判（期间每来一条重新计时），或**攒满 8 条立刻判**，先到先判。
  两个参数都可配；不再有「窗口内达到 N 条顺延一次」「最长等到 10 s」这类中间层
  （10 s 那一档在生态里对应的是「回复延迟」，不是决策窗口；见下）。
  判「说」→ 用整批消息唤醒主模型一次（仍走串行队列）；判「不说」→ 进入节流等待。
  依据：AstrBot 核心只有 0.1 概率、不攒批；enhance_mode 纯计数（`model_stack_size = 8`、无时间窗口）；
  angel_heart 用静默窗口（点名 1 s，新消息重计时）；group_chat 的 1~10 s 是**回复延迟**。
- **fallback（必须）**：没配置决策提供商、调用失败、超时时——**平台门控降级到「概率回复」**；
  概率也没配就降级到「仅触发」模式；autorun 走 `no_decision_action`（§4.11）。降级只记日志，
  不弹错误、不阻塞消息处理。可重试错误（429 / 5xx / 超时 / 网络）退避**重试 1 次**；
  不可重试（鉴权 / 配额）不重试。统一入口 `core/llm/decision_gate.decide_bool`。
- **决策输入（2026-11-11 定，2026-11-13 补入库口径）**：**本聊天**的内存环形缓冲（最近 20 条，可配；
  **重启即丢**；判「说」时随命中消息一并写入 `chat_messages`，判「不说」则不落库，见 §4.4）
  + **人设（`prompt.md` 全文，`persona_max_chars` 兜底）** + autorun 时的任务上下文；
  缓冲里只收 **user 正文**（带 sender_label；工具调用 / 工具结果 / 思考链一律不进缓冲），
  并把**本批消息标出来**。不读全局单会话的历史——
  单会话里混着别的平台的对话，用它判断「这个群现在该不该接话」等于瞎猜。
  缓冲在**白名单过滤 + 去重之后**记录，包含已唤醒的消息（否则决策模型看不到自己在回谁）。
  **state 用结构化对象**（协议收 string | object；openai_decisions 的 input 是字符串，dict 序列化成
  JSON 文本）。输出 boolean 概率，按阈值（默认 0.7）判定；不做文本生成、不进对话历史。
  参照：AstrBot 的 `group_chat_context`、enhance_mode 的按会话 300 条、angel_heart 的秘书模型，
  都是按聊天各存一份内存缓冲。
- **与入站待处理缓冲的区别**：这里的环形缓冲**只服务决策模型**（最近 N 条、只读、重启即丢）；
  已准入消息的排队与合批走 §4.4 的入站待处理缓冲，两者生命周期不同，**不合并存储**，
  只共用攒批器实现。

### §4.5 联网搜索

**现状（2026-11-06 核对）**：`behavior/search/` 已有引擎池（`bing` / `tavily` / `exa`）、归一化
`Result`、`EngineFailure`（带 provider / status / retry-after）、429 冷却、单次查询内每个引擎
只试一次；壳层 `tools/web_search.py` 统一渲染 markdown。实现细节见 `docs/forAiDoc/WEB-SEARCH.md`。

**v1 要改的**：把「固定三引擎 + `prefer_engine` 单值」换成 §3.5 的能力注册表（有序 + 可增删）。

| 字段 | 说明 |
|---|---|
| `id` | `bing` / `tavily` / `exa` / 用户新建的 `user-<slug>` |
| `kind` | `builtin` / `api`（Tavily 兼容协议）/ `mcp`（插件来源 v1.1） |
| `enabled` | 内置可禁用；`auto` 不可禁用 |
| 协议参数 | `api`：`base_url`（密钥在 `secrets.toml` 的 `[search.<id>] api_key`）；`mcp`：`server` + `tool` |
| 可删除性 | 内置不可删；用户新建可删 |

- **顺序即 fallback 顺序**；`auto` 固定第一条（不可拖动、不可删），语义仍是「按查询语言分流」。
- **fallback 顺序页**：顶部输入框写顺序（`bing,tavily,exa,…`），下方列表可拖动，双向实时同步。
- **失败语义**：429 → 按 `retry-after` 冷却（缺省 60 s），冷却中的引擎直接跳过、不算失败；
  其它失败记 warning 后试下一个；**全失败返回错误 JSON**，不把异常抛给模型层。
- **Exa 特例**：走 MCP（`mcp.toml` 的 `[servers.exa]`）；MCP 未连接时该条显示「不可用 + 原因」，
  不参与 fallback，也不记成搜索失败。
- **落点（2026-11-11 定：方案 A）**：引擎注册表单独一个 `<data>/config/search_engines.toml`
  （`[[engines]]` 数组，**顺序 = 写盘顺序**），与 `providers.toml` 同性质——结构化、走专用「搜索顺序」页；
  `search.toml` 继续只放扁平键（超时 / 条数 / 截断），留在通用设置页。`prefer_engine` 随注册表退役。
- **批次**：随 **S7 统一连接**做（注册表 + 搜索顺序页）；见 §5.1、§6。
- **管理入口**：搜索页（WebUI）改顺序 / 启停 / 新建；也可以直接编辑上面那个 toml。
  **不为此单开 CLI 子命令**——改配置用编辑器就够（AGENTS §2）。
- **不做**：引擎健康度定时自检（频率与成本都没定）、结果缓存、跨会话搜索历史。

**规则（沿用）**：

- 内置 **Bing**：不可删除（`auto` 固定第一条）、可禁用；
- 内置 Tavily / Exa：**可删除**（2026-11-18 定）；Tavily 无 key 时走 keyless 通道；
- 用户新建：只支持 **Tavily 兼容协议**的第三方端点 + MCP 来源；
- 插件提供：随插件启用出现、禁用后消失，不可单独删除（v1.1）。

### §4.3.1 思考链 / Reasoning

**现状（代码已有）**：
- `core/llm/message.py::Message` 已有 `reasoning_content: str | None`
- `core/llm/config.py::ModelConfig` 已有 `thinking_default: bool | None` 与 `capabilities` 含 `reasoning`
  （v1 把 `thinking_default` 改成**档位字符串 | None**）
- `core/llm/engine.py` 已在流式收集 `reasoning` 并在完成时写进 `Message`
- `core/llm/transport.py` 已解析 `reasoning_content`（OpenAI / DeepSeek 兼容）
- `behavior/loop.py` 已在 `Message` 里存 `reasoning_content`
- **缺**：messages 表无 `reasoning_content` / `reasoning_blocks` 两列、compact 时处理、WebChat 历史显示、
  档位配置、按协议回传

**落库（B1，2026-11-18 定）**：
- messages 表新增两列，均 NULLABLE、仅 assistant 消息有值：
  - `reasoning_content TEXT`：纯文本思考链。用途：历史界面显示 + DeepSeek / OpenRouter 的文本回传。
  - `reasoning_blocks JSONB`：**原样回传载荷**，形如
    `{"format": "...", "provider": "...", "model": "...", "blocks": [...]}`。
    用于 Anthropic `thinking` 块（含 `signature`）、OpenAI Responses 的 reasoning item（含
    `encrypted_content`）、OpenRouter `reasoning_details` 等**不可重写**的结构。
  - DeepSeek 直连的 `reasoning_blocks` 为 NULL：它的回传载荷就是 `reasoning_content` 纯文本。
- **不归一化 blocks**：`reasoning_blocks` 按提供方原样存、原样回，不做跨协议转换
  （避免 Open WebUI 式有损往返）；`reasoning_content` 只是显示与纯文本回传的投影。
  Anthropic / Responses 能从 blocks 提取文本时同步填 `reasoning_content`；纯 encrypted 提取不到就为 NULL。
- **流式过程中不写**，只在完成事件（`finish_reason`）时一次性写入，避免中间态污染。
- 工具调用轮次也可能带 reasoning（AstrBot 做法），一并落库。
- **不参与检索 / 查找**：记忆抽取、知识库检索、`chat.history.read` 的消费方都只读 `content`。
- 组装上下文时**默认不加载**思考链（省 token）；只有「本次请求实际保存过 reasoning 且该会话存在思考链记录」
  才从 PG 按需取。显示走历史查询，不走请求组装。

**Compact 处理（2026-11-18 定）**：
- **思考链不参与摘要**：compact 时只摘要 `content`，`reasoning_content` / `reasoning_blocks` 直接丢弃
  （不进摘要提示词、不写进 compact 行）。
  依据：AstrBot 的 compressor 只收集非 system 消息做摘要、ThinkPart 不进摘要上下文。
- 如需回溯某轮的思考过程，去 PG 按 `message_id` / `session_id` 取原始消息；compact 行不存思考链。

**显示**：
- WebChat 历史消息气泡：用户开「思考链」开关（§4.1 已定三项开关之一）时，若该消息有 `reasoning_content`，渲染可折叠的思考区块；关闭时完全不渲染。
- 流式阶段：实时渲染 `reasoning` delta（类型 `reasoning`），不等完成事件，用户可即时看到思考过程。

**档位配置（2026-11-18 定，不发明统一抽象）**：
- **不映射档位**。各提供商的档位名 / 语义不同，映射表必然漂移；Aris 只做**原样透传**：
  模型元信息存提供商原样的档位表，角色 / 模型配置填原样值，请求原样发给提供商。
- **模型元信息**（`providers.toml` 允许列表的元信息，缺失时用户手填）：
  - `thinking.efforts: list[str]` —— 该模型支持的档位原样列表（如 `["low","high","max"]`），UI 只展示这些；
  - `thinking.off_supported: bool` —— 是否支持显式关闭（如 OpenAI 的 `none`、DeepSeek 的 `disabled`）。
  - `thinking_default` 随之从 `bool | None` 改为**档位字符串 | None**（`None` = 不传、跟提供方默认）。
- **角色级**（`character.toml`）：`thinking: str | None`，填该模型 `efforts` 里的值或 off 标记；
  `None` = 不覆盖 → 用模型级 `thinking_default`。非思考模型（`capabilities` 无 `reasoning`）设了也忽略。
- **请求级**（`core/llm/message.py::Message.thinking`）：从 `bool | None` 改为**档位字符串 | None**
  （v1.0 未发布，breaking 可接受）。优先级：请求级 > 角色级 > 模型级 > 提供方默认。
- **UI**：设置页 / WebChat 的思考控件按当前模型的 `efforts` 渲染下拉；`off_supported=false` 时
  off 项置灰（如 Claude Opus 5 这类总是思考的模型，Polyant 的做法是锁定开、只留档位）。

**回传（2026-11-20 定：响应驱动的协议续接）**：
- **有则回传，无则不伪造**：
  - `reasoning_content`（纯文本）：实际保存过的 assistant 消息原样回传；未保存过 reasoning 的 assistant 历史不补字段、不填空。
  - `reasoning_blocks`（原始结构化状态，含签名 / 加密 / details）：同 `provider.id + base_url + model` 时原样回传；provider、model、base_url 任一变更即停用，不跨协议转换、不跨模型回传。
- **不伪造**：
  - 没有 reasoning 的普通 assistant 历史不补字段、不填 `" "` 或 `""`；
  - 只有**由 Aris 自己合成的 tool-call 轮次**（如知识注入工具），才在已验证兼容的路径上按占位策略处理；不做全局自动补占位。
- **原始结构只在同连接同模型下重放**：
  - 同 `provider.id + base_url + model`：回传 `reasoning_blocks`；
  - provider、model、base_url 任一变更：只回文本，不回原始 blocks。
- **不设全局占位配置**：删除 `thinking_replay_missing`；OpenRouter 实测空串 `""` 会被拒，单空格 `" "` 可用，仅在极少数合成轮次按已验证策略单独处理，不提前铺开。
- **跨模型 / 换连接**：只丢 `reasoning_blocks`，纯文本也不默认跨模型传；同 provider+model 且同连接时才可能保留文本。
- **同模型重试 / 工具循环不丢**；切回原模型仍可回传 blocks。
- **失败处理**：回传构造不做运行时探测；提供方拒绝按普通错误 / fallback 处理，不自动降级改请求。

**OpenRouter 支持（2026-11-19 定）**：
- v1 **不做官方预设**（用户手动新建连接、填 base_url / 模型）；OpenRouter 按
  OpenAI Chat Completions 兼容连接接入，`base_url = "https://openrouter.ai/api/v1"`，
  密钥放 `secrets.toml` 的 `[llm.openrouter] api_key`。
- 模型用 OpenRouter 的 slug 作为 provider 内的 `id` / `request_name`（如
  `deepseek/deepseek-v4-pro`）；完整标识是 `openrouter/deepseek/deepseek-v4-pro`。
  直连同名模型是 `deepseek/deepseek-v4-pro`，两者是不同模型条目；不做统一 id。
- Chat 响应同时可能有 `reasoning`（纯文本）、`reasoning_details`（数组）和 `reasoning_content`（别名）；
  S7 三者都解析：纯文本进 `reasoning_content`，数组原样进 `reasoning_blocks`
  （`format="openrouter-chat"`）。
- 回传按响应驱动策略：同 provider+model 有 `reasoning_details` 就原样回（顺序不可重排、
  不可修改）；没有就回 `reasoning_content`（OpenRouter 官方别名，等价于 `reasoning`）；
  两者都缺且实际保存过 reasoning 时填单空格 `" "`，无则不补字段。所有经 OpenRouter 的模型共用同一套，
  **不按 slug 分支**。

**提供商差异（2026-11-18 查官方文档，逐条核实）**：

| 提供商 / 协议 | 请求参数 | 响应字段 | 官方来源 |
|---|---|---|---|
| **OpenAI Chat Completions** | `reasoning_effort: none \| minimal \| low \| medium \| high \| xhigh \| max`（默认 `medium`） | 响应无独立 reasoning 字段（reasoning 计入 output） | developers.openai.com/api/docs/api-reference/chat/create |
| **OpenAI Responses** | `reasoning: {effort, context: auto \| current_turn \| all_turns}` | `reasoning` 对象（含 `summary` / `content`） | developers.openai.com/api/docs/api-reference/responses/create |
| **DeepSeek Chat Completions** | `thinking: {type: enabled \| disabled}`（`extra_body`）+ `reasoning_effort: low \| high \| max`（默认 high） | `reasoning_content` | api-docs.deepseek.com/guides/thinking_mode |
| **DeepSeek Responses / Anthropic 格式** | `reasoning: {effort: none \| low \| high \| max}` 或 `output_config: {effort: low \| high \| max}` | 同上 | 同上 |
| **Anthropic Messages** | 旧 manual：`thinking: {type: enabled, budget_tokens: N}`（≥1024、< max_tokens；**4.7+ 已废弃会 400**）；新 adaptive：`thinking: {type: adaptive}` + `output_config: {effort}` | `thinking` 块（带 `signature`） | docs.anthropic.com/en/docs/build-with-claude/extended-thinking |
| **OpenRouter Chat Completions** | `reasoning: {effort, max_tokens, enabled, exclude}`（统一参数；`include_reasoning` 为旧别名） | `reasoning`（string）+ `reasoning_details`（array）；`reasoning_content` 是 `reasoning` 的官方别名 | openrouter.ai/docs/guides/best-practices/reasoning-tokens |

注意：
- DeepSeek 官方有「请求档位 → 实际推理力度」映射表（minimal/low→low，medium/high/xhigh→high，max/ultra→max），
  **映射在提供商侧完成，我们不背**；透传即可。
- 思考模式下 DeepSeek 的 `temperature` / `presence_penalty` / `frequency_penalty` 无效（官方明示），
  设置页对思考模型应提示或禁用这三项。
- Anthropic 改 `budget_tokens` / 切换思考模式会使 prompt cache 失效（官方明示），频繁改档要记日志提示。
- OpenRouter 的 `reasoning_details` 顺序不可重排、不可修改；`reasoning_content: ""` 会被拒
  （400/500），非空占位 `" "` 可用（open-webui #34177）。
- OpenRouter 的 DeepSeek 模型同样要求有 reasoning_content 即回传；不按是否带 tools 判断。
  这是 OpenRouter 后端映射到 DeepSeek 官方约束，不是 OpenRouter 另加的规则。

**能力表**：模型元信息里的 `capabilities` 含 `reasoning` → 设置页显示「支持思考」；用户可手动勾/改。

**批次落点**：S6（消息模型定型 + messages 表加 `reasoning_content` / `reasoning_blocks` 两列）、
S7（能力表 + 按协议回传 + 响应驱动协议续接 + 请求参数透传 + 档位配置 +
OpenRouter 手动连接）、S8（WebChat 历史渲染）。

**图片发送投影（2026-11-03 定，AstrBot 同思路）**

- 消息里的图片**始终原样落库**（内容块 + `<data>/` 文件）；发送给模型只是**投影**，不改历史。
- 投影规则按当前模型的 `图形理解` 能力：
  - **支持** → 原生内容块发图；
  - **不支持** → 若开了「图片转述」→ 先转成文字描述再发；否则换成占位文本（如 `[图片]`），界面提示「当前模型看不到图」。
- **图片转述**（`multimodal.toml`，**随档**）：`image_caption.enabled`（**默认关**）、`provider` / `model`
  （指定一个视觉模型，可与主模型同一个连接）、`prompt`（可改，默认中文描述）；
  转述结果按**图片内容 hash 缓存**，同一张图只转一次；转述失败 → 退回占位 + 记日志，不阻断对话。
- **发送前预处理**（照 AstrBot，默认值可配）：最长边 **1280**（不放大）、编码后**严格小于 512 KiB**、
  自动修正方向、含透明通道用 PNG、GIF / 动图均匀抽 **9 帧拼 3×3**；重新编码时剥掉无用元数据。
  原始文件不动，预处理只生成发送用的预览；**预览按需生成、按内容 hash 缓存**（不逐轮重算）。
- **图片发送模式（2026-12-03 定）**：`multimodal.toml [image] send_original`（默认 `false`）——`false` = 发送预处理后的
  预览；`true` = **原图直发**（跳过缩放 / 重编码 / 抽帧 / 剥元数据 / EXIF 转向，原字节直发，质量优先；
  代价是更大的请求体与视觉 token）。转述输入跟随同一模式。多图原图可能超提供方请求体上限，
  提供方报错走正常错误路径，**不做自动回落**（实测后再议请求级预算）。

**全模态范围（2026-11-08 定）**

- **v1 不做视频内容块、不做实时视频**；内容块保留 `type` 扩展位，v1.x 再评估。
- **实时双工曾进 v1.0，2026-11-26 整体移出**（见 §4.28）；v1 的音频侧只做内容块，
  **不做独立 STT / TTS**，也不做双工会话。
- **音频做**：语音输入 / 输出作为内容块与能力适配的一部分，模型能直接收发音频就走内容块；
  **v1 不做独立 STT / TTS 管线**（见本节开头）。
  这也是「全模态」在 v1 的实际落点——**音频侧走内容块，视频侧不做**。

### §4.2 LLM 连接与提供商重构

**结论：provider = connection，只留一层。** 一个 provider 就是一条连接（`base_url` + 密钥 + 一组模型）。
同一 `base_url` / 密钥要讲多种协议，就建多条 provider；不设「连接 + 模型实例」双层，也不自动派生。

**协议族（`api_format`，配置在 provider 层）**

| `api_format` | 用途 | 取模型列表 |
|---|---|---|
| `openai_chat` | OpenAI Chat Completions 及兼容实现 | `GET {base_url}/models` |
| `openai_responses` | OpenAI Responses | 同上 |
| `anthropic_messages` | Anthropic Messages | `GET {base_url}/models`（有则用） |
| `systemone` | 决策模型 `/v1/systemone` | `GET {base_url}/models`（有则用） |
| `openai_decisions` | OpenAI Decisions | 不拉取，手填 |
| `openai_live` | GPT-Live 全双工（**v1.x**） | v1.0 不实现，加载器拒绝 |
| `local` | Aris 托管的本地模型（`inference` 运行时投影，**不写进 `providers.toml`**） | 由本地模型目录提供 |

- 协议族决定适配器，同一 provider 下的模型共用它。对话模型只能来自 `openai_chat` /
  `openai_responses` / `anthropic_messages` / `local`；决策模型只能来自 `systemone` /
  `openai_decisions` / `local`；**全双工 v1.0 不提供**（`openai_live` 与本地双工都在 v1.x）。
- 不再有每模型 `formats`；不再有用户可见的 `transport` 开关（SDK / httpx 是内部实现细节，本地走 IPC）。
- **不提供官方提供商预设，也不维护官方支持列表**：用户手动新建连接、填 `base_url` /
  模型。`api_format` 只描述协议，不描述厂商。

**id 稳定与重命名**

- provider id **创建后不可改**，作为模型引用的前缀；`name` 可改。
- 模型 id **创建后不可改**，在 provider 内唯一；`name` / `request_name` / 元信息可改。
  跨 provider 同名模型是不同模型。
- v1 不做改名级联。删除 provider / 模型前检查引用，仍被引用就**拒绝删除**并列出引用位置
  （`default_model`、`fallback_models`、会话切换、角色绑定、`decision.model`）；
  用户先解除引用再删。

**引用语法**

- 统一写成 `provider/model`：第一个 `/` 之前是 provider id，其余全部是 model id
  （model id 自身可以带 `/`，如 `openrouter/deepseek/deepseek-v4-pro`）。
- 解析先按第一个 `/` 切分，再在对应 provider 内精确匹配 model id；**不按模型 id 全局搜索**。
- `default_model`、`fallback_models[]`、会话切换、角色绑定、`decision.model`
  全部使用这一语法。
- `/models` 联网列表只用于展示与添加；加入允许列表后才可被引用。`provider_order` 只决定
  提供商展示顺序与 `/models` 默认拉取对象，**不参与 fallback**。

**配置形状**（完整 schema、引用检查与迁移步骤见 `docs/process/v1/S7-llm-connection.md`）

```toml
default_model = "deepseek/deepseek-flash"
provider_order = ["deepseek"]
fallback_models = ["openrouter/deepseek/deepseek-v4-pro"]

[[providers.provider]]
id = "deepseek"
name = "DeepSeek"
api_format = "openai_chat"
base_url = "https://api.deepseek.com"
timeout = 30

  [[providers.provider.models]]
  id = "deepseek-flash"
  name = "DeepSeek Flash"
  request_name = "deepseek-flash"
  context_length = 1000000
  capabilities = ["tools", "reasoning"]
  thinking_default = false
```

- **默认模型必配**：缺失 / 无效 / 指向非对话模型 = 配置错误（启动清单、`aris doctor`、
  `aris llm check` 都报错，对话功能不可用），不再静默取第一个。
- **fallback 是顶层全局一条链**，执行顺序以 §3.9 为准（占位 → 同模型同提供方重试一次 →
  全局链逐个尝试 → 停在占位）。删除每模型 `fallback_models`、`candidates_for()` 的跨提供方
  语义、`race_fallback` / 重试次数用户配置。
- 旧 `providers.toml` **不迁移**：加载器发现旧键（`default_provider_order` / `transport` /
  `formats`）直接报配置错误，`aris llm check` 打印新格式示例；CHANGELOG 标破坏性变更。
- **输出预算（2026-11-22 定）**：v1 只做全局 `chat.toml` 的 `max_tokens`（空 = 不传，用提供方默认）。
  「某个模型单独设输出上限」**归属模型元信息**（与 `context_length` / 模态同级），v1 不实现覆盖逻辑，
  v1.x 再加；**不做 `extra_body` 这类自由请求体**——跨协议 fallback 会让只对某一协议有意义的键
  落到另一协议上，把「换个提供方就能跑」打折。

**模型列表与能力测试**

- 按 `api_format` 决定如何取 `/models`；返回里带上下文长度 / 模态等元信息就直接展示，
  没有就给用户手动编辑（是否支持思考 / 工具 / 图形理解 / 语音）并允许手动增删。
- **允许模型列表**（持久化）与**联网获取列表**（不持久化）分开；「+」把模型加入允许列表；
  再次获取仍按允许列表过滤。fallback 只能从允许列表里选。
- **模型列表只增不自动删**：`/models` 没返回、但实际可请求的模型必须能手动保留。
- **能力测试**：单模型测 + 该提供商允许模型一键全测；探测文本（PONG）、图片（极小图）、
  工具（假工具 ping）；实测到的上下文长度等真实值写回允许模型列表。
- **取消 models.dev**：元信息由提供商接口直接提供；缺失显示「未知」并允许手填，不阻塞。

**手动切换**（2026-11-01 定，参考 AstrBot `/provider`；随时可用）

- WebChat：输入框底部下拉，只列**允许模型列表**，显示当前模型；切换**只影响当前会话**，
  可一键设回全局默认；
- 消息平台：`/#model` 列出允许模型列表（当前、序号、可达性 ✅/❌，每行 `provider/model`），
  `/#model <序号>` 与 `/#model provider/model` **两者都支持**切换，同样会话级持久化（写角色绑定）。
  可达性为**配置可达性**（本地投影或已配置密钥，不发起真实网络请求）。**不设 `/#provider`**：
  选模型就等于选提供方，两套命令只会互相打架；提供方只作为展示字段。
- 全局默认模型在设置页配置，新会话继承；**只有管理员能切**的规则待 v1.x 主管理员账户落地时补权限门，
  v1 先不设（见 `todolist.md`）。

**与决策模型 / 全双工的关系**

- 决策模型与对话共用 provider 抽象，但**协议族与调用入口独立**：
  `decision.model = "provider/model"`（废弃 `decision.provider_id`），不从 `default_model` /
  `fallback_models` 里选，也没有自己的 fallback 链；失败降级到概率 / 规则（§4.12）。
- **全双工 v1.0 不提供**：只保留 `full_duplex` 能力名与 `FullDuplexAdapter` 接口文档（§4.28）；
  v1.0 不建适配器 / `full_duplex.toml` / 语音入口。
- 本地 provider 固定 id `local`，由 `inference` 在装配时投影成内存 provider（不落
  `providers.toml`）；`local/<model>` 可以进 `fallback_models`，加载 + 推理都计入本次请求总预算，
  预算不够 / 加载失败 / busy 就跳下一条，不自动下载（§4.29）。

- 提供商配置在 `providers.toml`；密钥只在 `secrets.toml`；`providers.toml` 只写 key 名。

### §3.9 core 优化范围

已定进 v1，只动三块，不做全量重写：

1. **LLM 引擎拆分 + fallback 重写**：`core/llm/engine.py` 拆成「流式消费 / 故障处理 / 重试与降级」
   三块，收出 provider 边界，并按下面的新口径**推翻现有三层**。
2. **工具循环可控性**（2026-11-27 细化）：
   - **工具执行中可中断**；每个工具在子线程跑，`should_stop` / abort + 超时都能中止等待；
     **queued 不启动、active 被取消**；**已发生副作用不回滚**；**每个 `tool_call` 都补一条 `tool` 消息**
     （见下方硬约束），合成 `cancelled` / `timeout` / `sibling_not_executed`。
   - **每工具统一超时**：`chat.toml` `tool_timeout_s`（**默认 120**，`0` = 不限）；per-tool `timeout_s`
     覆盖（`None` 跟随全局，`0` 不限）；超时**作为工具结果返回**，不整轮挂（AstrBot 同款）。
   - **结果截断与错误归一**：统一返回 `ToolResult(ok, content, error_code, truncated)`；
     截断 `max_result_chars`（per-tool；全局 `tool_result_max_chars` **默认 20000**，`0` = 不限；
     `None` 跟随全局），超长截断 + `truncated=true` + 原始长度（不存文件，先不做 turn-wide 总预算）；
     `error_code`：`not_registered / bad_arguments / tool_error / timeout / cancelled / sibling_not_executed`；
     **出错不抛给模型，不整轮失败**（沿用宽容降级）；**单工具失败不发报错文案**（§4.27 C 不在范围）。
   - （现在超时与异常都靠工具自己处理——改。）
3. **工具循环并行调用**（2026-11-27 修订；2026-11-08 原口径见下）：模型一次返回多个 `tool_call` 时，
   **默认串行**；**并行做成实验性** `chat.toml` `tool_call_concurrency`（Vercel `toolCallConcurrency`，
   **默认 `1` = 串行**，`0` = 不限，`≥2` = 上限）；**`concurrency_safe` 可选、不写即不可并行**；
   **写类默认串行、副作用顺序必须可预期**。

**并行语义（实验性开启时，保底不变）**

- 按模型**发出顺序**排程；**连续的 `concurrency_safe`（只读、不抢状态、不需要顺序）可重叠**，受 `tool_call_concurrency` 上限；
- **`read_only=false` / 非 safe = 关卡**：前面全部结束 → 自己独占 → 后面才开始；写之间串行；
- **结果恒按发出顺序回填**；**模型「写完再读」的顺序因此保住**（你的担心）；
- **eager 不绕过关卡**；`concurrency_safe` 解析失败 fail-closed → 串行；
- 记忆维护（compact / 事件抽取 / 两周记）本身**在 chat 串行队列里、不加锁**，不与工具并行（`MEMORY.md`）。

> **与 2026-11-08 原口径差异（2026-11-27 改定）**：原「按并发安全标记决定并行、写串行」**并行默认开**；
> 现改为**默认串行 + 并行实验性**。其余（写串行、顺序可预期）不变。仓库 §3.9 此条已被本条覆盖。

**eager 执行（2026-11-27 定；不只是全双工）**

- **eager = 检测到工具头开始监控参数流；一个**完整**工具调用输出完就立即执行，不等整轮流结束；同时继续检测下一个。**
  **不是参数还没吐完就执行**；**截断 / 坏 JSON / 没收齐 → 不执行**（`max_tokens` 切断参数 → `bad_arguments` 不执行；
  Anthropic `INVALID_JSON` / OpenCode `toolInputError` 同款）。
- **`chat.toml` `eager`，四个模式，默认 `native`**（显示名中文；id slug）：

| 显示名 | id | 协议有原生「单个 call 输出完」信号 | 协议没有 |
|---|---|---|---|
| **默认** | `wait` | 等整轮结束再执行 | 等整轮结束再执行 |
| **原生**（**默认选这个**） | `native` | 用原生信号提前执行 | **不提前**，退回默认 |
| **兼容** | `auto` | 用原生信号 | **自己判断 JSON 收齐**再提前执行 |
| **强兼** | `manual` | 也自己判断 JSON 收齐 | 自己判断 JSON 收齐 |

- **默认 `native`（2026-11-27 定）**：原生信号安全地减少延迟、**不额外增加错误**；「为减延迟而增加错误」得不偿失；
  `auto`（兼容）仍可选。
- **原生信号分协议**（适配层吐统一 `tool_call_ready`；做 `ToolCallAssembler`）：
  Anthropic `content_block_stop`；OpenAI Responses `response.function_call_arguments.done`（+`output_item.done` 兜底，
  有兼容实现漏发后者）；**OpenAI Chat Completions 无 per-call done** → `native` 下**不提前**；
  `auto`/`manual` 下用 JSON-seal 启发式 + `finish_reason=tool_calls` 兜底；**`max_tokens`/`length` 截断不 finalize**；
  provider 分片差异 contract 测试；**原生信号不可信时用 `manual`（强兼）**。
- **eager 一旦一个 call 准入并开始执行 → 本轮不再 fallback / 不再同模型重试**（与「已执行工具后不切换」一致）；
  provider 在 seal 后报错 → **本轮失败**（不切 fallback）；已 seal 未执行 → 合成 `cancelled`；
  **provider 级重试一次 / fallback 只在首个 seal 之前**；**只读 eager 已执行无害但仍算已执行工具**。
- **中断**同上；**不撤销已吐内容/已执行工具**；**不做持久/后台 eager**（durable execution 不保留，v1 不做）。
- 全双工已移出 v1；执行器做成**独立模块**，v1.x 可复用；**工具结果投影到语音（不念 JSON）随语音 / 全双工 v1.x**。

**`ToolSpec` 新增字段（2026-11-27 定；保守默认，老工具不改能跑；MCP hint 只用于并发/展示不作安全保证）**

| 字段 | 默认 | 含义 |
|---|---|---|
| `concurrency_safe` | `False` | **可选**；能不能跟别的工具同时跑；**只读 + 幂等 + 不抢状态 + 不需要顺序**才 `true`；**不写 = 不可并行、只能串行**；fail-closed |
| `read_only` | `False` | 会不会改东西；纯查不写 `true`（对应 MCP `readOnlyHint`）；`http_request` 算写；记忆读工具 `true`、记忆写工具 `false` |
| `timeout_s` | `None` | 见上；`None` 跟随全局、`0` 不限 |
| `max_result_chars` | `None` | 见上；`None` 跟随全局、`0` 不限 |

**`http_request` 双层（2026-11-28 定 `#10`）**：
- **`timeout_s`（整工具，我们 executor）** vs **`http_request_timeout_seconds`（HTTP 请求本身，`http_request`，20s，`<data>/config/search.toml`）**，**两层不同**；
- **`max_result_chars`（executor 最终外层，20000）** vs **`http_request_max_chars`（工具内，4000，`<data>/config/search.toml`）+ `max_length`（模型每次读长度）+ `start_index` 续读 + 缓存全文**，**两层不同**；
- **优先级 `min`，不叠加同层双截**：per-tool 覆盖 > 工具内部 > 全局 `tool_timeout_s=120` / `tool_result_max_chars=20000`；**`http_request_timeout_seconds=20 < tool_timeout_s=120`**，**`http_request_max_chars=4000 < tool_result_max_chars=20000`**；
- **`0` = 不限，但需要说明**：**`timeout_s=0` / `tool_timeout_s=0` = 不限时**；**`max_result_chars=0` / `tool_result_max_chars=0` = 不截断**；
  **`http_request_max_chars=0` = 工具内部不截断**；**`http_request_timeout_seconds=0` = 内层 HTTP 不限时**（仍受外层 `timeout_s`/`tool_timeout_s` 兜底）；
  **`0` 不等于「输出为空 / 不输出」**；**`null`/不写 = 跟随下一层 / 全局，不是 `0`**；`max_length` 单独是模型每次读长度，不和 `http_request_max_chars` 混；**`start_index` 续读读 `http_request` 自己缓存的全文**；
- **`http_request` 算写**（POST/PUT/PATCH/DELETE）→ `read_only=false`,`concurrency_safe=false`,**串行**。

**不加**：`needs_confirmation`（v1 无人在环确认；autorun 门控另算）、`destructive` / `idempotent`（写默认悲观串行；MCP hint 仅展示留后）、
`taskSupport`（不做服务端任务式；eager 是 client 侧）、`exclusive`（写关卡已覆盖）、`openWorldHint`（不影响执行留后）、per-call 谓词 `concurrencySafe(args)`（v1.x）。

**统一返回** `ToolResult`；**没跑的也回一条「未执行」**；**结果按发出顺序回填**；协议序列化时 Anthropic `is_error` /
`INVALID_JSON`、OpenAI tool message content 各自映射；对模型仍是文本 / JSON content。

**实验性呈现**（§3.3）：`eager`（普通项，4 值，默认 `native`）+ `tool_call_concurrency`（**`experimental=true`**，默认 `1`）
**分开两项**；**不支持 per-value 实验**；**`experimental` 整项**进「实验室」tab + 原 tab；`advanced` / `hidden` 另算。

**fallback 口径（2026-11-08 定，推翻现有三层）**

- **默认模型必须显式配置**：`providers.toml` 顶层 `default_model`；缺失 / 无效按**配置错误**处理
  （启动清单与 `aris doctor` 报错，功能不可用），不再静默取第一个可用模型。
- **全局一条 fallback 链**：`providers.toml` 顶层 `fallback_models = [...]`，有序；**没有**
  每模型自带链，也**没有**「同模型换提供方」的自动横向链。**模型以 `provider/model_id` 标识**
  （如 `deepseek/deepseek-v4-pro`、`openrouter/deepseek/deepseek-v4-pro`）：同一 provider 内 id
  唯一，跨 provider 可同名但视为不同条目；fallback 链写完整标识，要跨线路就显式列两条。
  （旧每模型 `fallback_models` 字段在 S7 退役。）
- **请求流程**：
  1. 用默认模型请求（会话显式切换过的模型，失败后同样走下面的链）；
  2. 出错 → **立即按报错文案四态（§4.27 ⑬）发出占位**，消息平台与 WebChat 一致；
  3. **同模型、同提供方重试一次**；
  4. 仍失败 → 按全局 fallback 链逐个模型尝试，直到成功；
  5. 链走完仍失败 / 根本没配链 → **停在占位，等下一次请求**；下一次仍从默认模型开始。
- **不粘滞**：本次 fallback 成功不改变下一次请求的起点，也不在会话里记「降级中」。
- **不做竞速**：删掉 `stream_deltas_race` 与降级后竞速恢复（AstrBot / opencode / AIRI 都不做）。
- **已输出内容后不切换**：一旦流过真实内容或执行过工具，失败就直接进错误处理，不再重试 / 降级，
  避免重复文本与重复工具副作用（三家一致）。
- 占位**保留**：fallback 成功后的回答接在占位后面，WebChat 也不替换 / 撤回，保持与消息平台一致。
- **契约已同步**：`docs/forAiDoc/LLM-PROVIDER-MGMT.md` 已按本口径改写；施工细节见
  `docs/process/v1/S7-llm-connection.md`。

**硬约束（中断）**：工具执行中途被中断时，**必须为每个已发出的 `tool_call` 补一条 `tool` 消息**
（内容如「已中断」），再结束本轮；否则下一轮请求会因 `tool_call` 缺少对应 `tool` 结果被
OpenAI 兼容提供方拒绝，DeepSeek 的工具调用约束同理（`reasoning_content` 回传 + `tool_call` 配对），
不能只回滚 user 消息了事。

---

### §3.5 能力注册表与统一连接

整套可扩展能力用同一套模型：

```text
能力域 = 注册表 + 条目
条目   = { id, 来源(内置|API|MCP|插件), 协议类型, 配置字段, 启用态, 可删除性 }   # 插件来源 v1.1 才出现
能力域 = { 是否有序（故障降级 / 优先级）, 顺序配置, 是否允许新建/删除 }
```

- 适用：搜索引擎、LLM 提供商、embedding；TTS / STT **不在 v1**（随语音批次再纳入），
  **消息平台先不套用**（形态不同，单独设计）。
- 顺序列表只表达**展示顺序与默认优先级**，**不做竞速、不参与故障降级**；LLM 的
  `provider_order` 只用于提供商列表展示与 `/models` 默认拉取，降级链由 `providers.toml`
  顶层 `fallback_models` 定义（§3.9）。顶部输入框 + 可拖动列表双向同步；新条目默认追加到末尾。
- 统一连接页：LLM / MCP / 搜索 / embedding 的**对外连接**集中在一个页面配置；
  TTS / STT 的连接分类随语音批次再加，v1 不留空分类。
- 条目来源与可删除性规则见各功能域章节。
