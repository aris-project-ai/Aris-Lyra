# S5 本地推理（本地模型 · 运行时 · embedding）

> 状态：已完成（细节 2026-11-17 ~ 11-18 定；施工与验收见 `S5b-inference.md`，发布 `alpha-v0.6.0`）
> 代码入口：`src/aris/inference/`（待建）、`<data>/runtime/`、`<data>/models/`
> 事实查看：`aris inference status`（规划）、`aris inference models list`（规划）、`aris components list`
> 上游契约：`docs/process/v1.0.0-plan.md` §4.29（本地模型体系）、§4.28（双工，v1.x 搁置）、§4.6（embedding）

## 1. 一句话

把「装运行时 → 下模型 → 起 worker → 管显存 → 供向量」这条本地推理链路做成**一个模块、一套协议、
一组可被 mock 的接口**，且**不污染主进程**。

> **范围变更（2026-11-18，2026-11-20 补决策模型）**：v1.0 本地做 **embedding**、
> 「用户自行添加的 chat 模型」与**决策模型**（Aris 托管、与远端 `systemone` provider 同一套适配器）；
> 决策模型**暂不预置推荐**（没实测过，见 `v1.0.0-plan.md` §4.12）。
> **本地双工整体延后到 v1.x**（没有开源模型同时满足真双工 + 工具 + 中文 + 可用硬件）。
> **全双工整体移出 v1.0（2026-11-26）**，云端与本地都不做；契约 §4.28 仅作 v1.x 参考。

## 2. 出口条件（DoD）

| # | 验收 | 判据 |
|---|---|---|
| 1 | 模块可开关且无副作用 | `modules.toml` 关掉 `inference` 后 `aris services list` 无 `inference.` 前缀；import 不注册服务、不登记迁移 |
| 2 | 运行时供给幂等 | `aris inference runtime install llama_cpp --variant cpu` 重复执行不重建；`runtime.json` 记录 backend / variant / python / packages |
| 3 | GPU 变体受闸门约束 | 探不到 CUDA 时装 `cu124` 直接拒绝并给出可行变体；探测结果不写进配置 |
| 4 | 模型下载可恢复 | 中断后续传；sha256 不符拒绝入库；`models list` 显示 model / artifact / backend / runtime 四层 |
| 5 | worker 协议可 mock | 纯 Python mock worker 跑通 load / chat / decision / unload / ping；同一套 schema 校验器对 mock 与真 worker 双跑 |
| 6 | 帧与错误码受控 | 超过 16 MiB 的帧被断开并记 `proto.frame_too_large`；`proto.*` / `worker.*` / `runtime.*` / `model.*` / `device.*` / `busy.*` / `decision.*` 各有触发用例 |
| 7 | 双工时序 **延后到 v1.x**（本地双工不做；云端适配器另立文档） | — |
| 8 | 调度规则生效 | 同模型第二次 load 被拒；预算不足拒绝并列出可卸载项；**强制加载不记忆**（第二次仍拦）；空闲卸载按加载方式生效 |
| 9 | embedding 可用且可换 | Granite 97M ONNX 在 worker 内产出 artifact 维度，**不定死 384**；prefix / pooling 来自 artifact；**@384 仅 Matryoshka 质量档**；`store.embed` 经总线取向量；预热失败只降级不挂 serve |
| 10 | 无 GPU 不假绿 | 无 GPU 环境下真机用例 `pytest.skip` 并说明原因；mock 用例必须全绿 |
| 11 | 安全边界成立 | socket 0600 / 目录 0700；worker 环境变量不含任何密钥；`trust_remote_code` 只出现在内置适配器常量与用户高级选项，且有日志 |
| 12 | 崩溃与孤儿可恢复 | 超过 `restart_max_attempts` 后停止并标 `failed`；残留 socket / pid 启动时被清理（有用例） |
| 13 | 日志不泄漏 | `[chat]` 行可关；`sk-` / `Bearer` / `api_key=` 被替换为 `[REDACTED]`；超长单条截断并标记 |
| 14 | 全检通过 | `bash scripts/check.sh` |
| 15 | 决策能力可托管 | `decision` 模型在目录 / 调度 / 页面可见；mock worker 跑通 `state + questions → answers(probabilities)`；没有可用模型或加载失败时 provider 不可用并降级，不影响其他功能 |

## 3. 模块结构与运行时供给

### 模块与命名

- **独立模块** `src/aris/inference/`，服务前缀 `inference.`；**不扩进 `store`**——当年把 PG 与
  embedding 都放 `store` 只是因为「都在本地 + 只有一个模型」，模型可换 / 多后端之后不成立。
- **术语四层**（S5b 起把「变体」单列）：**本地模型**（用户可见条目）/ **推理后端**（llama.cpp、
  ONNX Runtime、vLLM-Omni）/ **变体**（同一后端按硬件区分的产物）/ **运行时**（`<data>/runtime/`
  下的隔离 venv）。代码里不用 `runtime` / `engine` / `serving` 当模块名——`runtime` 已被
  `behavior/runtime.py` 与 `<data>/runtime/` 占用，`engine` 指 `core/llm`，`serving` 特指对外 HTTP。
- **变体在安装期决定**：ONNX 的 EP / llama.cpp 的 CUDA 编译版本都是**编进 wheel 的**，运行期换不了。
  实测标准 `onnxruntime` 只带 CPU EP（`get_all_providers()` 认得 19 个，`get_available_providers()`
  只有一个）。变体清单：ONNX `cpu` / `cuda` / `openvino` / `directml`（**仅 Windows**），
  llama.cpp `cpu` / `cu124` / `rocm72` / `vulkan`。
- **`openvino` 是变体不是后端**：它提供 OpenVINO EP 而不是另一套推理引擎；
  没有 Intel GPU / NPU 时会退回 CPU 执行（可装、无加速），所以闸门放行。
- **层级**：`inference` 是**叶子基础设施模块**，只依赖 `infra` / `core`，不碰数据库、不 import
  业务模块；`store` 经总线调 `inference.embed` 取向量，方向恒为单向。
- **子包**：`catalog/`（推荐清单 + 自定义 + manifest）、`download.py`、`runtime/`（后端 venv 供给）、
  `worker/`（受管子进程 + 协议 + mock）、`backends/`（各后端适配器 + base 接口）、`scheduler.py`
  （加载 / 卸载 / 预算 / 单实例 / 多会话）、`service.py`（总线门面）、`tools.py`、`conf.py`。
- **配套**：`store/embedding/` 的 Bekko provider 退役，向量计算挪进 `inference/backends/`，
  `store` 只保留表结构与向量读写；`infra/paths.py` 的可重建清单补 `runtime`。
- **v1 不做用户自带后端**：只支持内置后端；custom worker 留到以后的插件体系，v1 只保留接口位置，
  不承诺协议稳定。

### 接入方式

- **标准接入流**：本地模型与外部提供商共用 `ProviderConfig` / `LLMModel` / 模型选择器 / fallback /
  角色绑定；本地条目在装配时投影成固定 id `local` 的 provider，引用写 `local/<model>`。
  与远端的差别由适配器承担——远端走 HTTP（`api_format`），本地走 IPC；配置文件里不写 `transport`。
- **决策模型是例外：不是 LLM，单独一类 `decision provider`**；不参与 chat 的模型选择 / 角色绑定 / `default_model` / chat fallback，只投影成决策 provider，
  由 `decision.toml` 的 `model = "provider/model"` 选择。
- **专用管理面**：下载、运行时安装、worker 生命周期、GPU / VRAM、加载 / 卸载由本地模型管理器负责；
  配置写 `<data>/config/inference.toml` / `<data>/models/` 下的 manifest，**不写 `providers.toml`**；
  启动 / 装配时投影成内存里的 provider 条目。
- **不设本地特权通道**：引擎不按「本地 / 远端」硬编码分支；两边都投影成同一种 provider 记录，
  远端与本地适配器实现同一接口。`base_url` / `api_key_env` 对本地为空，不伪造。

### 目录

```text
<data>/runtime/
  llama_cpp/cu124/0.3.37/venv/
  vllm_omni/auto/0.32.0/venv/
  onnx_runtime/cpu/1.32.0/venv/
  <backend>/<variant>/current -> <version>   # 每个后端 × 变体各一个指针
  run/<worker>.sock          # 运行期 socket
```

> 原图只画了一个 `current`；多后端 × 多变体并存时一个指针不够，故指针落在
> `<backend>/<variant>/` 下（S5b 实现时按这个来，语义不变）。

- `<data>/runtime/` 属**可重建**层；`infra/paths.py` 的 `REBUILDABLE_PATHS` 要补 `runtime`。
- socket 文件 0600、目录 0700；worker pid 文件同目录，启动时清理残留。

### 安装

> 版本策略见 `docs/forAiDoc/DEPENDENCIES.md`：**worker 依赖不锁精确版本**，只约束主版本范围，
> 装最新兼容版并写进 `runtime.json`。

- 统一走 `uv`：`uv pip install --python <venv>/bin/python --extra-index-url <index> <spec>`。
- 装完写 `runtime.json`：`backend / variant / python / packages / aris_version / installed_at`。
- 变体名用 wheel 索引名（`cpu` / `cu124` / `rocm72` / `vulkan`），与 `llama-cpp-python` 的索引一致。

### 更新与卸载

- **蓝绿，不原地升级**：新版本装进新目录 → 校验 → 原子切 `current` → 保留旧目录一轮；失败切回。
- 卸载：删目录 + 清 socket / pid；被任何 artifact 引用时拒绝并列出占用方。

### 校验与探测

- 校验只做三件事：目录存在、解释器可执行、关键包能 `import`。不校验文件哈希（`uv` 已保证）。
  失败标 `runtime.broken` 并给重装指引。
- GPU 探测：`nvidia-smi` / `rocm-smi` / `vulkaninfo` + `/sys/class/drm`；**只作闸门、不落盘**。
- 磁盘：安装前按 wheel 体积 × 2 检查剩余空间；模型下载另算。
- 离线：支持自定义 index 与离线模式；离线时**禁止自动下载**，缺什么直接报错。

### 版本事实（2026-11-17 实测）

- `llama-cpp-python` 0.3.37 的 GPU wheel 是 `py3-none`，不绑 Python 版本；`manylinux_2_35` 要求
  glibc ≥ 2.35；CUDA wheel 不带 CUDA runtime / cuBLAS，要系统驱动 + 匹配 toolkit。
- `vllm-omni` 稳定版 0.32.0（0.33 只有 rc1），`requires-python >=3.11,<3.14`。
- `onnxruntime` 1.32.0 有 cp311–cp314；**没有 cp315**，所以 embedding 只能跑 worker。
- 所有 worker 统一 **Python 3.13**；主进程 v1.0 目标 **3.15**。

## 4. 模型目录与下载

### 四层

| 层 | 字段要点 |
|---|---|
| `model` | id、显示名、上游仓库、license、`verified`、备注、能力（chat / full_duplex / decision / embedding / tools / vision / audio）；「同一模型单实例」按这层判定 |
| `artifact` | id、model_id、格式（gguf / safetensors / onnx）、量化、文件清单（path / sha256 / size）、`min_vram_mb` |
| `backend` | `llama_cpp` / `vllm_omni` / `onnx_runtime`；由格式决定，可多个 |
| `runtime` | Python 版本 + wheel 变体 + 后端包版本 |

### 能力来源

1. 模型文件元数据：HF `config.json`（decision 模型看 `DecisionConfig` / `model_type: jev`）、
   GGUF header（含 decision 元数据与模板）、ONNX 输出形状；
2. 下载源 API：license、`base_model`、语言、gated 状态、文件体积；
3. 后端声明：该后端能提供 chat / full_duplex / decision / tools / multi-session / 流式中的哪些。

**决策模型的门槛**：必须带 decision 元数据（GGUF decision 头；HF `DecisionConfig` 仅作识别依据）；
**v1 本地只承诺 llama.cpp 的 decision GGUF**，HF 原生模型是否转 GGUF / 加后端由 T10 验证。
普通 chat 权重 / chat GGUF 不能声明 `decision` 能力（Transformers 的 `--decision-config` 提示式包装
不是原生校准，v1 不用）。`llama.cpp` 只对 decision GGUF 提供 `/v1/systemone` 语义，
`llama-cpp-python` 是否暴露对应入口**未验证**；绑定层技术选型在 T10 spike 里定
（候选：`xllamacpp` 的 `handle_systemone()`；若与 chat 绑定冲突，再决定是否拆独立 runtime，
不把冲突带进 chat）。

加载后**探测校正**实际值（可用上下文、实际 `max_sessions`、pooling 是否生效），不一致记日志并以实际值为准。

### 下载

- 来源：**默认 ModelScope**（国内直连），可一键切 HuggingFace；支持自定义镜像与离线模式。
- 断点续传 + sha256 校验；校验失败拒绝入库并保留可重试状态。
- 磁盘：下载前检查空间，不足就拒绝并给出需要多少。

## 5. worker 协议

### 连接与分帧

- 每 worker 一条 Unix domain socket，多 session 复用，session 用 ID 区分。
- 帧格式 `[type: u8][length: u32 BE][payload]`；`0x01` = CONTROL（msgpack map），`0x02` = AUDIO（裸 PCM16LE）。
- 控制与音频共用同一帧头，不混用两套读取器。

### 硬约束

- 一律 `read_exact`：Unix socket 会短读。
- 单帧上限 16 MiB，超限断开并记 `proto.frame_too_large`。
- 统一大端，不做自适应。
- 读循环独立成 task，**不放进可取消分支**（取消会丢已读字节）。

### 音频块

20 ms 一块：16 kHz 入 640 B、24 kHz 出 960 B；线上只走 PCM16LE 单声道，采样率由能力声明。

### 消息族

```text
握手   hello{protocol{major,minor}, backend, backend_version, python}
       ready{protocol, capabilities}
生命周期 load / loaded / unload / unloaded / ping / pong / shutdown
chat   chat.start / chat.delta{seq, kind} / chat.end{finish_reason, usage}
       chat.cancel / chat.error{code, retryable}
决策   decision.decide{req_id, state, questions} / decision.result{req_id, answers, usage}
       decision.error{req_id, code, retryable}
双工   full_duplex.open{instructions, voice, ref_audio} / full_duplex.opened
       full_duplex.audio_in{session, seq, pcm} / full_duplex.text_in
       full_duplex.text / full_duplex.audio_out{seq, pcm, rate} / full_duplex.event
       full_duplex.truncate{item_id, audio_end_ms} / full_duplex.close
```

决策消息只传 `state` + `questions`，返回每个问题的类型、概率与 `confidence`，**不生成文本**；
调用方按 `decision.toml` 的 `timeout_seconds` 取消，worker 不自行延长。

### 背压与取消

- 主进程 → worker 的 `audio_in` 用有界队列，满了**停发不丢帧**。
- worker → 主进程的音频以 `full_duplex.event{name:"playback.ack"}` 为水位，未播完的音频不无限缓冲。
- 取消按 `req_id` / `session_id` + `seq`；取消后 worker 停止生成并以 `finish_reason="cancelled"` 收尾。
- **已发出的音频收不回**：由主进程发 `full_duplex.truncate` 截断播放（§4.28 硬约束 3）。

### 错误码

| 命名空间 | 典型码 | 处置 |
|---|---|---|
| `proto.*` | 版本不兼容 / 未知消息 / 帧超限 | 断开 |
| `worker.*` | 崩溃 / 超时 / 孤儿 | 重启或标记失败 |
| `runtime.*` | venv 缺失 / wheel 不匹配 | 不可重试，提示重装 |
| `model.*` | 不存在 / 校验失败 / 格式不符 | 不可重试 |
| `device.*` | 无设备 / OOM | 可重试（降量化 / 换变体） |
| `busy.*` | `session_limit` / `model_loading` | 可重试（带建议） |
| `decision.*` | `not_supported`（普通 chat 权重）/ `invalid_question` | 不可重试 |
| `full_duplex.*` | `text_unsupported` 等能力缺失 | 不可重试 |

每条带 `code` / `message` / `retryable` / 可选 `detail`。

### 版本协商与看门狗

- `major` 不同直接拒绝；`minor` 向后兼容；能力一律靠 `ready.capabilities` 分支，不靠版本号猜。
- `ping` 5 s，连续 3 次无 `pong` 判僵死 → kill + 重启；退出码非 0 记 `worker.crashed`。
- 启动清理残留 socket / pid（对齐 PG 的同类教训）。

## 6. 双工适配（v1.x 参考，v1.0 不实现）

> **全双工整体移出 v1.0（2026-11-26）**：本节保留为 v1.x 施工参考，v1.0 不实现云端或本地双工；
> 契约见 `docs/process/v1.0.0-plan.md` §4.28。模型事实见 `docs/process/v1.0.0-plan.md` §4.29。

### 内核事件

| 内核事件 | 来源（vLLM-Omni） |
|---|---|
| `full_duplex.opened{capabilities}` | `session.created` |
| `full_duplex.speech_started` / `stopped` | `input_audio_buffer.speech_started` / `stopped` |
| `full_duplex.speak_start{response_id, item_id}` | `response.speak` |
| `full_duplex.audio{seq, pcm, ms}` | `response.output_audio.delta` |
| `full_duplex.text_delta{seq}` | `response.output_text.delta` |
| `full_duplex.listen` | `response.listen` |
| `full_duplex.ended{reason}` | `response.done` |
| `full_duplex.played_ms{response_id, ms}` | 我们 → `playback.ack` |

`reason` 取值：`barge_in` / `client_cancelled` / `new_response` / `eos`。

### 播放确认

- 播放端每 50 ms 上报累计 `played_ms`；后端据此提交历史（MiniCPM-o 用 `playback_commit_policy=ack_only`）。
- **收到 ≠ 播放**；Aris 的 transcript 与记忆写入都以 `history_committed` 为准，不自己先记。

### 打断（顺序固定）

1. 本地停播；
2. 取最终 `played_ms`；
3. `response.cancel`（仍在生成时）；
4. `conversation.item.truncate`（带 `item_id` / `content_index` / `audio_end_ms`）；
5. `output_audio_buffer.clear`。

截断后的 transcript 标记「未播完」，注入给其他角色时不带被截掉的部分。

### 重连

- 保存 `session_id` + `resume_token` + `last_received_server_event_seq`。
- `session.resumed` → 重放积压事件继续。
- `session.expired` / `session.resync_required` → **新建会话并明确告知上下文已断**。
- `session.replaced` → 同一会话被另一连接顶替，主动让位并记日志。
- 后端心跳 `session.heartbeat_ack` 与 worker 的 `ping` 分开：前者会话层，后者进程层。

### 能力差异

| 能力 | 处理 |
|---|---|
| `supports_barge_in=false` | 禁用打断交互并在 UI 明示 |
| `supports_audio_truncate=false` | 只停播 + cancel，记 `full_duplex.truncate_unsupported` |
| `tools=false` | 配了工具就启动告警并禁用 |
| `input_modes` 不含 text | 文本输入走 chat 模型 |
| `chunk_period_ms` | 直接作为 UI「反应延迟」预期（MiniCPM-o = 1000 ms） |

### 落库口径

> 以下规则 v1.x 由云端双工适配器复用；本地双工同批或更晚，事件名以各云端协议为准。

- 用户语音不存原文件，只存转写（`conversation.item.input_audio_transcription`）。
- Aris 侧只存**实际播出**的文本：用 `response.output_audio_transcript.delta` 与 `played_ms` 对齐，
  未播的尾巴丢弃；消息记 `truncated=true` / `played_ms`，`source` 区分 `text` / `full_duplex`。
- 音频输出不存；v1 不做回放。

### 打断

- 不是可配策略：听模型的。收到停止 / 截断信号立刻停播，回传实际 `played_ms`。
- `supports_barge_in=false` 的模型没有这回事，UI 明示。

### 工具（实验特性，默认关）

- 约定：instructions 里要求模型需要工具时输出标准标记；主进程解析转写流、剥掉标记、执行工具。
- 结果用 `conversation.item.create` 写进历史（`input.text.append` 对原生双工被拒）。
- 未验证：标记会不会被念出来；结果进历史后模型会不会主动接着说。验证前默认关。

## 7. 调度与生命周期

### 模型选择（2026-11-18）

- 全局默认模型 + 角色可设置自己的模型（实时切换）；未设置的角色用全局默认。
- 不做「模型绑定角色」：同一本地模型被多角色指向时按多 session 共享，能力不够就 `model_busy`。
- 决策模型不参与这套选择，由 `decision.toml` 的 `model` 选（§4.12）。

### 状态机

```text
available → installing → installed → loading → ready ⇄ busy → unloading → installed
                                   ↘ failed{code}
```

同一模型单实例；切换 artifact 等于卸载再加载。

### 并发

| 场景 | 行为 |
|---|---|
| chat | 请求串行 + 有界队列，满了返回 `busy.queue_full` |
| 决策 | 请求串行；调用方已有节流 / 攒批，worker 不排队，超时直接失败并由调用方降级 |
| 双工支持多会话（v1.x） | 并行，上限 `max_sessions` |
| 双工不支持多会话（v1.x） | 第二路返回 `busy.model_busy`，带占用角色与建议 |

### 显存预算

- `已加载占用 + 本次需求 ≤ 预算` 才允许加载；预算可被 `max_vram_mb` 覆盖。
- 不足时**拒绝并列出可卸载项与各自占用**；默认**不自动驱逐**。
- **强制加载每次都要确认**：只对当次生效、不持久化、不记忆上次选择（占用情况随时会变）。
  失败记 `device.oom` 并保持原状态；成功仅本次标 `forced` 供审计。

### 空闲卸载

| 加载方式 | `idle_unload_min` |
|---|---|
| 预热 / 显式加载（`auto_load=true`，角色当前绑定） | 0（不自动卸） |
| 按需加载（试模型 / 临时切换） | 10 |
| embedding | 0（常驻） |

- 手动卸载任意状态可用；使用中弹二次确认并说明会中断当前回复。
- 按 `auto_load` 预热；**embedding 必预热**；决策模型被 `decision.model` 绑定时按显式加载处理，
  不自动卸，未绑定则按需（10 min）。

## 8. embedding

- provider 两类：`local`（本 worker，onnx_runtime 为主、openvino 可选）与 `remote`（OpenAI 兼容 HTTP）。
- v1 实际只能走 worker（主进程 3.15 没有 onnxruntime wheel）。
- **推荐默认**：`ibm-granite/granite-embedding-97m-multilingual-r2`（97M / 384 维 / 32K /
  Apache-2.0；官方带 ONNX + OpenVINO 产物）。**Bekko a25m 不再推荐（推荐 Granite R2；不是写死在代码里的唯一模型）**，从推荐清单移除。
- **质量档**：`granite-embedding-311m-multilingual-r2` 用 Matryoshka 截到 384 维（311M / 768 原生 /
  32K / Apache-2.0），比 97M 高约 4.7 分，代价约 3 倍算力。
- **同尺寸替代**：`harrier-oss-v1-270m`（270M / 640 维 / MIT）质量更高但维度不同，要新表 / 迁移；
  jina v5 nano 是 CC-BY-NC，许可证不合适；Qwen3-Embedding-0.6B CPU 太慢，暂不推荐。
- **旧库直接删除（2026-11-17 定）**：现有 embedding 库只有测试数据，切换到 Granite R2 时
  **删表重建、不做迁移**；迁移方法（库绑模型身份 + 影子表重建）保留，正式数据 / 换机时再用。
- Granite 是 ModernBERT + CLS pooling，不是 Bekko 的 mean pooling；优先 raw ONNX Runtime
  （worker 3.13 有 wheel）或独立 worker，不把 `optimum-intel` / `transformers` 冲突带进主 venv。
- 库绑模型身份；多维度按库记录；换模型走影子表重建。
- query / document 前缀与 pooling 由 artifact 声明，不按模型名硬编码。
- 批大小 / 线程进 `inference.toml`；CPU 线程默认取核数一半、上限 8。
- 预热失败降级：检索与记忆写入降级并记 error，不挂 serve。

## 9. 施工顺序

| 步 | 内容 | 依赖 |
|---|---|---|
| T1 | 模块骨架 + `register()` + 服务前缀 + paths 补 `runtime` | 无 |
| T2 | 运行时供给：目录、安装、蓝绿、校验、探测 | T1 |
| T3 | 模型目录 + 下载（四层、校验、续传、磁盘） | T1 |
| T4 | worker 协议 + mock worker + schema 校验器 | T1 |
| T5 | `llama_cpp` 后端（chat） | T2 / T3 / T4 |
| T6 | `onnx_runtime` 后端（embedding）+ `store` 侧改走总线 | T2 / T3 / T4 |
| T7 | `vllm_omni` 后端 + 双工适配 **延后到 v1.x**（本地双工不做） | — |
| T8 | 调度（状态机、队列、预算、强制加载、空闲卸载） | T5 / T6 / T7 |
| T9 | 页面数据接口（只给数据模型，页面由开发者设计） | T8 |
| T10 | `decision` 能力（与 S11 联动）：catalog 元数据、worker 决策消息、绑定入口 spike（`llama-cpp-python` / `xllamacpp`）、页面徽章与测试 | T4 / T5 / T8 |

T5 之后即可端到端试跑 chat；T6 决定 embedding 能否切换；T7 本地双工延后 v1.x，不阻塞 v1。
T10 只做能力与托管链路，**不预置模型、不写推荐**；门控与 `decision.toml` 仍归 S11。

## 10. 测试

- **mock 优先**：CI 全链路用 mock worker，不加载模型、不需要 GPU。
- **契约测试**：同一套 schema 校验器对 mock 与真 worker 双跑，防协议漂移。
- **决策链路**：mock worker 跑通 `decision.decide → decision.result`（三类问题、概率归一、超时、错误码）；
  真决策模型在选定模型后另加 integration 用例，**v1.0 不预置**。
- **GPU 集成**：跑 chat（llama.cpp）一条最短路径；双工（vLLM-Omni）随本地双工延后 v1.x，
  不阻塞 v1。真机用例标记为可选档位。
- **性能基准**：记录加载耗时、首 token 延迟、embedding 单条延迟、决策单次延迟，只做趋势对比不作门槛。
- **无 GPU 不假绿**：真机用例在无 GPU 时 `pytest.skip` 并写明原因。

## 11. 页面结构（2026-11-18 定稿方向）

> 给画图用：只写页面、元素、状态；不列字段名。界面文案用中文（草图上的英文只是绘图工具限制）。

**页面职责**：这台机器能跑什么、装了什麼、现在在跑什么；能装运行时、加模型、加载切换。

结构草图：`docs/process/assets/local-models-2026-11-18.png`（主页面卡片列表 + 管理弹窗；图上英文只是绘图工具限制）。

### 主页面

- 标题 + 右上动作：刷新 / 新建（加模型）
- 模型列表：**卡片网格**，一张卡 = 一个模型
  - 卡内：名称、类型徽章（普通 / embedding / 决策；双工 v1.x）、当前文件与后端、状态行、两个圆形按钮
    （运行/停止、管理）
  - 状态行要能区分：未下载 / 已下载未加载 / 加载中 / 运行中 / 忙碌 / 卸载中 / 失败
- 卡片之外、不占主区的三样：
  - **运行时**：折叠成一行（后端 × 变体 × 版本 + 装/更新），没装时是提示条
  - **下载**：进度出现在卡片上；多任务时另有一条队列入口
  - **硬件**：一行状态（可用 GPU / 仅 CPU / 显存余量），点开看明细
- 必须覆盖的状态：首次四空、加载中、下载中、校验中、显存不足、运行时损坏、下载失败、
  离线、无 GPU（正常态）

### 管理弹窗（新建 / 管理共用）

1. **来源三选一**：
   - 推荐模型：从内置清单选，程序自动处理文件与校验，用户不填路径
     （**决策类型 v1.0 暂不预置推荐**，见 `v1.0.0-plan.md` §4.12；清单为空时该来源置灰 / 隐藏，只留下面两项）
   - 从网络下载：贴 HF / ModelScope 链接或仓库名；能取到上游 sha256 就自动校验
   - 从文件导入：选本地文件 → **弹窗声明风险**（会复制一份到 `<data>/models/`、原文件不动、
     本地文件通常没有上游校验、磁盘占用会翻倍）→ 确认后复制
2. **类型**：普通大语言模型 / embedding / 决策模型（决定后续可用参数与后端；双工类型 v1.x）
3. **文件列表**：同模型的多个文件都在这里（格式 / 量化 / 体积 / 能否在当前硬件跑 / 推荐标记），
   未下载的可直接下载；已下载的可选为「当前」
4. **运行参数**：上下文、GPU 层数、线程（带默认值）
5. **加载方式**：是否随启动自动加载
6. **高级选项**（默认折叠）：手写启动 / 加载参数；开启前弹风险确认，写入后记日志
7. **限制说明**：如「决策模型只做判定，不生成文本，也不进聊天」
   「决策模型 v1 只支持 GGUF，HF 原生模型暂不支持」
8. 动作：保存 / 下载 / 加载 / 卸载 / 删除 / 打开上游仓库
9. embedding 类型额外一个动作：**设为默认**（知识库与记忆使用）
10. 决策模型保存后投影成 provider 条目，出现在 `decision.toml` 的 `model` 选择器里

### 设置弹窗

| 区块 | 内容 |
|---|---|
| 默认 embedding 模型 | 选择，只能选已下载的 |
| 显存预算 | 自动探测值 / 手动覆盖 |
| 空闲卸载 | 按需模型分钟数；显式加载模型是否自动卸载 |
| 并发线程 | CPU 推理线程数 |
| 下载 | 来源（默认 ModelScope）、镜像地址、离线模式 |
| 高级 | worker 重启次数与窗口、日志是否记录对话正文 |

### 确认弹窗

- **加载确认**（仅显存不够）：需要多少 / 现有多少 / 差多少 / 可卸载项 / 取消 / 仍然加载（仅本次）
- **卸载确认**（仅使用中）：谁在用 / 会中断什么 / 取消 / 仍然卸载

### 版式约束

- 长在右侧内容区，标题左上、动作右上；手机侧栏为覆盖式
- 管理**用弹窗，不用右侧抽屉**（带鱼屏下抽屉太窄）
- 深浅色都要成立

### 参照而非照搬

同模型多文件在业界的两种做法：**LM Studio 式**（按模型分组、展开文件列表、标硬件适配与推荐）；
**Ollama 式**（每个量化是独立 tag，扁平列出）。Aris 取前者：卡片按模型分组，文件列表放管理弹窗，
避免同一模型出现多张卡。

## 12. 安全与生命周期（2026-11-18 定）

### 权限边界

- socket 文件 0600、所在目录 0700：同机其他用户连不上（不开 TCP 已是第一层）。
- worker 与主进程同用户，**不提权、不 setuid**；`umask 077`，日志与临时文件默认他人不可读。
- worker 环境变量只传必要的（线程数、设备、日志级别），**不传 `secrets.toml` 里的任何 API key**。

### 资源与崩溃

- v1 **不做 cgroup**：需要 root 或 systemd，与「便携、不注册系统服务」冲突。
- CPU 推理给 worker 加 `nice`（默认 +5），避免打满整机导致主进程与 WebUI 卡顿。
- OOM 只杀 worker，主进程不受影响；状态转 `failed.device_oom`。
- 崩溃重启可配：

  ```toml
  [worker]
  restart_max_attempts = 3
  restart_window_s = 600
  ```

  退避 2 / 8 / 30 秒；超过次数**停止自动重启**，页面给「重试」。反复崩溃通常是模型文件问题，重启无意义。

### 孤儿清理

- worker 写 pid 文件与 socket；启动时逐个检查：pid 是否存活、命令行是否仍是本项目的 worker。
- 不是就清掉 socket / pid；是就拒绝启动并提示「已有实例在跑」。

### 代码执行边界（硬规则）

- **`trust_remote_code` 只由内置适配器携带**：v1.x 接本地双工时，MiniCPM-o 4.5 的官方
  vLLM-Omni 启动命令带 `--trust-remote-code`，这是**推荐模型的固定适配参数**，不是给用户的通用权限。
- 社区 / 自定义模型默认不开；模型管理页的**高级选项**允许用户手写启动参数（vLLM-Omni 是 CLI 参数，
  llama.cpp 是加载参数），默认折叠、开启需风险确认、写入后记日志。
- 代价要写在页面：需要自定义代码的模型**不能装**，不做「我知道风险，放行」的开关。
- GGUF 里的 chat template 交给 llama.cpp 渲染（C++），不由 Python 侧执行 Jinja。

### 日志

- **单文件**：沿用 `<data>/logs/YYYY-MM-DD/aris.log`，不新增文件、不新增保留策略（现有 10 MB 轮转 / 30 天）。
- 行内带频道：`[boot]` / `[chat]` / `[tool]` / `[llm]` / `[worker]`。
- `[chat]` 行默认写、可整体关闭；关闭后运维日志一条不少。
- 格式：一行一条，`cid` / `session` / `turn` 作关联键；工具调用与结果各一行（参数记摘要、结果只记字节数）。
- 媒体只写占位：`[image 1200x800]` / `[audio 3.2s]`，不落原文。
- 写入前脱敏：`sk-…` / `Bearer …` / `api_key=…` → `[REDACTED]`；单条超长截断并标 `…[+N]`。
- `aris logs export` 导出时**默认剔除 `[chat]` 行**，避免对话原样进 issue。
- 审计（`core/audit.py`）仍只在内存环形缓冲，**不落盘、不含内容**。

### 文件完整性

- 下载完成时算一次 sha256，写入 manifest，并记 `size + mtime`。
- 加载时只比对 `size + mtime`；不符则转「需重新校验」，不做无条件全量哈希（8 GB 文件太重）。

## 13. 测试（2026-11-18 定）

### 分层

| 层 | 跑什么 | GPU | 进公共 CI |
|---|---|---|---|
| 单元 | 帧编解码、状态机、能力解析、预算判定 | 否 | 是 |
| 契约 | mock worker 全链路（load / chat / decision / embed / unload）；schema 校验器对 mock 与真 worker 双跑 | 否 | 是 |
| 真模型（无 GPU） | **只跑 embedding**：Granite 97M ONNX 走完整链路；决策模型选定后再加 | 否 | 是（integration 档） |
| 真模型（GPU） | vLLM-Omni 双工最短路径（v1.x，本地双工延后） | 是 | 否 |
| 基准 | 加载耗时、首 token、embedding 单条延迟、ingest 吞吐 | 视情况 | 否 |

### 为什么 CI 只跑 embedding 真模型

本地模型体系的目标是「本地优先」，而实际长期在本机跑的主要是 **embedding** 与（开启后的）**决策模型**；
chat 与双工在个人机器上不一定常开。所以：

- integration 档下载 Granite 97M ONNX（~400 MB）并缓存，跑：摄入 → 检索 → 换模型重索引的最小链路；
- 断言：artifact 维度、同文本同向量（容差内）、prefix / pooling 按 artifact 生效、`store` 侧经总线取到结果；
- 决策模型（S11 / T10）复用同一套小模型 harness；**v1.0 暂不选定模型**（没实测过），CI 只跑 mock，
  真模型用例等选定后再加，不进公共 CI。

### CI 档位（对齐现有 `ci.yml`）

| 档 | 内容 |
|---|---|
| `check` | ruff / format / mypy + 单元 + 契约（mock），不下载模型 |
| `integration` | 上面 + 真库 + embedding 真模型 |
| `smoke` | `aris serve --dry-run` + 页面数据接口能起 |

**连带改动**：主进程切 3.15 时 `ci.yml` 的 `python-version` 同步更新；embedding 组移出主依赖后
`check` 档不再装 torch，会明显变快。

### 基准

- **本地脚本**：`scripts/bench.py` 写 JSON 历史，**不设阈值、不进 CI**。
- 只比同机同配置的相对值；换机、换后端变体的绝对值不可比，不做跨机对比。
- 记录项：运行时安装耗时、模型加载耗时、首 token 延迟、embedding 单条延迟、摄入吞吐。
- 将来若要在 CI 里做性能门禁，用 **CodSpeed simulation 模式**（不依赖墙钟，抗共享 runner 噪声），
  不拿 `pytest-benchmark` 的墙钟数字去卡阈值。

### 兼容矩阵

- 后端 × 变体（cpu / cu124 / rocm72 / vulkan）写成文档表，标「已验证 / 未验证 / 无法验证」。
- CI 只跑 `cpu` 列；GPU 变体由发布前的人工验证补，结果写进 Release 说明。
- 无 GPU 环境下 GPU 用例 `pytest.skip` 并写明原因，**不假绿**。

## 14. 打包与体积（2026-11-18 定）

### 体积账

| 东西 | 体积 |
|---|---|
| 代码 + WebUI 静态产物 | 几 MB |
| llama.cpp CPU 运行时 | ~150 MB |
| llama.cpp CUDA 运行时 | ~900 MB + 系统 CUDA runtime |
| vLLM-Omni 运行时（含 torch） | 2.5 GB 以上 |
| Granite 97M ONNX（fp32 / INT8） | ~390 MB / ~98 MB |
| MiniCPM-o Q4 GGUF | ~8.3 GB |

**包内只放代码**（与 S13 的 M1 路线一致：只装源码 + `uv.lock` + 启动器，解释器由 uv 运行期装）。
运行时与模型一律进 `<data>/`，否则 deb / Arch 包起步就是 GB 级。

### 安装时机

- **主 venv**：装包 / 首启时 `uv sync --frozen --no-default-groups`（不装 `dev`、不装 embedding 组）。
- **推理运行时**：**用户点「启动」时才装**。点启动若发现缺运行时，弹窗给出两种选择：
  - **自动选择**：按探测结果选变体（GPU 可用 → CUDA / ROCm / Vulkan，否则 CPU；NPU 可用时也可选）
  - **手动选择**：列出全部变体与体积，用户自选
  只想用云端 API 的用户从头到尾不会碰本地运行时，数据目录保持干净。
- **模型**：**用到时才下载**（与 §4.6 / §4.9「首次启动不做任何初始化」一致）——
  建知识库、启用记忆、或在页面选本地 embedding 时才下；也可在模型库提前手动下。

### 磁盘与离线

- 装运行时前按 wheel 体积 × 2 检查空间；下模型前按文件体积 × 1.2 检查。
- 不足时给具体数字与建议（删哪个模型 / 换小量化 / 清理运行时旧版本），不抛 traceback。
- 离线：禁止自动下载；缺运行时或模型时给「需要联网」的明确提示，并提示可配置镜像。

## 15. 用户可见术语（2026-11-18 定）

| 层 | 用词 | 不用 |
|---|---|---|
| 模型 | 本地模型 | 本地推理 / 本地部署 |
| 同一模型的多个权重 | **量化版本** | 文件 / 变体 / artifact |
| 执行框架 | **推理后端**（llama.cpp / vLLM-Omni / ONNX Runtime） | 引擎 |
| 装好的后端 | **运行时**（含 CPU / CUDA / ROCm 变体） | 环境 / venv |
| 正在跑的模型 | **运行中** | 已加载实例 |
| 只做判定的模型 | **决策模型**（只做判定，不生成文本） | 判定模型 / 分类器 / 小模型 |

按钮与状态：

| 位置 | 用词 |
|---|---|
| 卡片按钮 | **启动 / 停止** |
| 第二按钮 | **设置** |
| 新增 | **添加模型** |
| 下载 | **下载** |
| 状态 | 未下载 / 已下载 / 启动中 / 运行中 / 停止中 / 出错 |

## 16. 错误与提示文案（2026-11-18 定）

| 场景 | 文案 |
|---|---|
| `busy.model_busy` | 这个模型正在给「{角色}」用，暂时没法再开一路。可以等它说完，或换一个模型。 |
| `busy.queue_full` | 排队已满（{n} 条），这条没有提交。稍后再试。 |
| `device.oom` | 显存不够：需要 {need} MB，现有 {free} MB。可以降一档量化、换后端，或先卸载别的模型。 |
| `runtime.broken` | 运行时损坏（{backend} {version}）。重新安装可以修好。 |
| `decision.not_supported` | 这个模型没有决策能力，不能当决策模型用。请换一个带决策能力的模型。 |
| `model.checksum` | 下载校验没通过，文件可能不完整。重新下载。 |
| 无 GPU | 当前只能用 CPU 推理，速度会慢一些。 |
| 离线模式 | 离线模式：不会自动下载运行时和模型。 |
| 强制加载 | 仍要加载？只对这一次生效，下次显存不够还会再问。 |

新增用户可见文案一律走 `t()`，不硬编码在业务逻辑里（AGENTS §1 / §5）。
### §4.29 本地模型体系

**定义**：本地模型 = **由 Aris 自己管理、经 CMCB 直连、不经过 HTTP API** 的模型。
LM Studio / Ollama 即使跑在同一台机器上，也属于**外部提供商**（走 OpenAI 兼容 HTTP），不进本地模型页。
「直接接入」允许**受管子进程 + IPC**，不要求与主进程同进程；对外不暴露 HTTP 端口。

**模型不锁死（2026-11-17 定）**：Aris 只维护**推荐 / 已验证**清单，用户可添加其他模型；
**普通 chat 模型、双工模型、embedding 模型、决策模型都适用，不只双工**。
每个模型声明 backend、能力（chat / full_duplex / decision / tools / vision / audio）、资源需求与验证状态。
**本地推荐只做 embedding（2026-11-18 定，2026-11-20 补决策模型）**：chat、双工与决策模型都不给本地推荐——
chat 留给用户自行添加（不锁死、可装），双工整体延后（见下），决策模型**尚未实测、暂不推荐**（§4.12）。
仍**不按模型名硬编码**；未验证模型可安装，页面标「未验证」。

**模块与命名（2026-11-17 定）**

- **独立模块 `src/aris/inference/`**，服务前缀 `inference.`。**不扩进 `store`**：当年把 PG 与
  embedding 都放 `store`，只是因为「都在本地 + 只有一个模型」，模型可换 / 多后端之后不成立。
- **术语三层**：**本地模型**（用户可见条目）/ **推理后端**（llama.cpp、vLLM-Omni、ONNX Runtime、
  SGLang-Omni）/ **运行时**（`<data>/runtime/` 下的隔离 venv）。代码里不再用 `runtime` / `engine` /
  `serving` 当模块名——`runtime` 已被 `behavior/runtime.py` 与 `<data>/runtime/` 占用，`engine` 指
  `core/llm`，`serving` 特指对外 HTTP。
- **层级**：`inference` 是**叶子基础设施模块**，只依赖 `infra` / `core`，不碰数据库、不 import
  业务模块；`store` 经总线调 `inference.embed` 取向量，方向恒为单向。
- **子包**：`catalog/`（推荐清单 + 自定义 + manifest）、`download.py`、`runtime/`（后端 venv 供给）、
  `worker/`（受管子进程 + 协议 + mock）、`backends/`（各后端适配器 + base 接口）、`scheduler.py`
  （加载 / 卸载 / 预算 / 单实例 / 多会话）、`service.py`（总线门面）、`tools.py`、`conf.py`。
- **配套**：`store/embedding/` 的 Bekko provider 退役，向量计算挪进 `inference/backends/`，`store`
  只保留表结构与向量读写；`infra/paths.py` 的可重建清单补 `runtime`（`AGENTS.md` §6 已写、代码缺）。

**模型目录与能力来源（2026-11-17 定）**

- **四层结构**（对齐 Jan / cortex.cpp 的做法：模型条目 + 引擎作为独立可安装对象 + 格式约束）：

  | 层 | 内容 |
  |---|---|
  | `model` | 基座身份：显示名、上游仓库、license、`verified`、备注；「同一模型单实例」按这层判定 |
  | `artifact` | 格式 + 量化 + 文件清单（path / sha256 / size）：同一基座的 BF16 safetensors 与 Q4_K_M GGUF 是两个 artifact |
  | `backend` | 能跑该 artifact 的后端：`llama_cpp` / `vllm_omni` / `onnx_runtime`；由格式决定，可多个 |
  | `runtime` | 实际安装的运行时：Python 版本 + wheel 变体（`cpu` / `cu124` / `rocm72` / `vulkan`）+ 版本 |

- **能力以三层来源为准**，不让人工在清单里写预期值：
  1. **模型文件元数据**：HF `config.json`（`architectures` / `max_position_embeddings` /
     `hidden_size` / `torch_dtype`）、GGUF header（`context_length` / `embedding_length` /
     `chat_template`）、ONNX 输出形状（embedding 维度）；
  2. **下载源 API**：license、`base_model`、语言、gated 状态、文件清单与体积；
  3. **后端声明**：该后端能提供哪些接口（tools / full_duplex / multi-session / 流式），与具体模型无关。
  加载后用**探测校正**实际值（可用上下文、实际 `max_sessions`、pooling 是否生效），不一致记日志并展示实际值。
- 人工只标两样：`verified`（我们真机跑过没有）与**推荐最低显存**（标来源：官方 / 实测 / 估算）。
- **v1 不做用户自带后端**（2026-11-17 定）：只支持内置三个后端；custom worker 留到以后的插件体系，
  v1 只保留接口位置，不承诺协议稳定。

**运行架构（已定）**

- 主进程承载 CMCB、LLM 引擎、WebUI、模型选择器；**目标 Python 3.14（v1.0 硬性，2026-11-17 定）**：
  worker 隔离解掉了本地模型的版本限制；非 embedding 依赖实测在 3.15 全部可解析。
  **embedding 因此必须走独立 worker**（主进程不再装 `onnxruntime` / `openvino` / `torch` 那套），
  主 venv 同时瘦身。pyproject / CI / AGENTS §5 的切换在施工批次落地时一起改，**文档不提前宣称已升级**。
- **所有推理 worker（含 embedding）统一 Python 3.13**（2026-11-17 定）：llama.cpp 的 `py3-none`
  wheel、vLLM-Omni（`>=3.11,<3.14`）、vllm（`<3.15`，`cp38-abi3`）、`onnxruntime`（cp313 有 wheel）
  在 3.13 上同时成立，一套版本覆盖全部后端。**这是 v1 的起点不是永久值**：wheel 矩阵升级时跟着升，
  版本号写成常量、不散落。
- **chat / 全双工 / 决策模型**统一走**受管子进程 worker**，主进程只做编排与总线：
  - **chat**：`llama.cpp`（`llama-cpp-python`，GGUF；CPU / CUDA / Vulkan / ROCm 按后端选 wheel）；
    支持 OpenAI 风格工具调用（需模型模板 / chat format 对上）；
  - **决策**：带 decision 元数据的 GGUF（llama.cpp `/v1/systemone` 口径）；worker 内直接取概率，
    供 `core/llm` 的 `systemone` 适配器经本地 IPC 调用；HF 原生 `DecisionConfig` 模型要不要
    支持，T10 验证后再定。**v1.0 不预置模型、不推荐模型**，绑定入口施工时验证（§4.12 / S5 T10）；
  - **双工（v1.x）**：`vLLM-Omni`，worker 内用 `DuplexOmni` / `InlineDuplexClient`，不起 `vllm serve`、
    不开 WS 端口；v1.0 本地双工整体延后。本地模型目录见 `docs/process/v1/S5-local-inference.md` §4。
- **embedding**：一并大改；**走独立 worker**（主进程 3.15 装不了 `onnxruntime` / `openvino`），
  执行方式按 backend 能力 + 配置（S5 文档 §8）；worker 与 chat 共用 3.13 运行时版本。
- **运行时隔离**：`<data>/runtime/` 下**每个后端一个 venv**（2026-11-17 定）；优先后端可单独安装 /
  卸载、互不牵连，`uv` 从缓存硬链接所以磁盘代价可控。主 venv 不被 GB 级 CUDA wheel 污染。
- IPC：Unix domain socket + 长度前缀 msgpack，**不开 TCP**；音频帧走二进制字段。
- worker 生命周期、模型加载 / 卸载、显存 / 设备由本地模型体系统一管理；GPU OOM 不炸主进程。
- **同一模型同时只运行一个实例**：不为同一模型起多个 worker；多角色 / 多会话复用该实例。
  能否并行按模型能力协商（如 vLLM-Omni 的 `supports_multi_session`），不支持则排队。
- worker **不是 CMCB 模块**：不注册服务、不 import 业务模块；CMCB 仍在主进程内，worker 只是
  本地模型模块的实现细节（不破坏「CMCB 单进程」约束）。

**worker 协议（2026-11-17 定）**

- 每 worker 一条 Unix domain socket，多 session 复用；`[type:u8][len:u32 BE][payload]` 分帧，
  控制走 msgpack、音频走裸 PCM16LE；单帧上限 16 MiB，一律 `read_exact`。
- 背压、取消、错误码命名空间、版本协商、看门狗、mock worker 的做法见施工文档。

**接入方式（2026-11-17 定，2026-11-20 按 provider 单层收敛）**

- **标准接入流**：本地模型与外部提供商共用 `ProviderConfig` / `LLMModel` / 模型选择器 / fallback /
  角色绑定；本地条目在装配时投影成固定 id `local` 的 provider，模型引用写 `local/<model>`。
  与远端的差别由适配器承担——远端走 HTTP（`api_format`），本地走 IPC；**配置文件里不写 `transport`**。
- **决策模型是例外**：不参与 chat 的模型选择 / 角色绑定，只投影成决策 provider，
  由 `decision.toml` 的 `model = "provider/model"` 选择。
- **专用管理面**：下载、运行时安装、worker 生命周期、GPU / VRAM、加载 / 卸载由本地模型管理器负责；
  配置写 `<data>/config/inference.toml` / `<data>/models/` 下的 manifest，**不写 `providers.toml`**；
  启动 / 装配时投影成内存里的 provider 条目。
- **不设本地特权通道**：引擎不按「本地 / 远端」硬编码分支；两边都投影成同一种 provider 记录，
  远端与本地适配器实现同一接口。`base_url` / `api_key_env` 对本地为空，不伪造。
- **删除引用检查同样适用**：本地模型被 `fallback_models` / 会话 / 角色 / `decision.model`
  （v1.x 再加全双工入口）引用时，`aris inference models remove` 拒绝删除并列出引用位置。
- **不对单会话双工模型排队（v1.x）**：`supports_multi_session = false` 时，第二次会话直接返回
  `model_busy`（带占用角色 / 建议换模型），不等待、不做隐藏降级。

**为什么 vLLM-Omni 不进主进程**：主进程目标 Python 3.14 装不上（其 `requires-python <3.14`），
且它要求 `transformers>=5.16.1,<5.20.0`（0.33.0rc1 实测），与 embedding 组 `transformers<5.1` 互斥；
隔离的 3.13 venv 同时解掉两个冲突。

**运行时选型（2026-11-17 复核，含 PyPI 实测）**

- **chat**：选 `llama-cpp-python` 做主 chat 后端；其 GPU wheel 是 `py3-none`，不绑 Python 版本
  （上游 README 的「3.10–3.12」是旧信息）。glibc ≥ 2.35、CUDA wheel 不带 runtime 等约束见施工文档。
- **双工**：在已核实候选里，vLLM-Omni 是唯一同时满足「真双工 + 工具调用 + 文本输出」的成熟运行时；
  PyPI 最新稳定版 **0.32.0**（2026-10-28），0.33 只有 `0.33.0rc1`；其余候选：

| 候选 | 结论 |
|---|---|
| vLLM-Omni 0.32.0（stable） | 选为主运行时；隔离 3.13 venv 解 Python / transformers 冲突 |
| llama.cpp-omni | C++ / GGUF、MiniCPM-o 专用、未见到工具接口、CLI 只吃音频；不作主运行时 |
| MiniCPM-o PyTorch | 依赖 `decord` / `torchaudio` / `librosa`，Python 3.14 兼容性未完全核实；且重；备选 |
| SGLang-Omni 0.2 | Python `<3.13`、`transformers==5.19`；阻塞 |
| Moshi | Python 3.14 可用，但仅音频、无文本 / 工具；不适合 |
| Step-Audio 2 | 有工具调用，但未见真双工；不是替代 |

**运行时供给（2026-11-17 定）**

- `<data>/runtime/<backend>/<variant>/<version>/venv` + `current` 指针；**每个后端一个 venv**。
- **蓝绿更新，不原地升级**；校验只做「目录在 / 解释器可跑 / 关键包可导入」。
- GPU 探测只作闸门、不落盘；离线模式禁止自动下载。安装与切换细节见施工文档。

**调度与生命周期（2026-11-17 定）**

- **同一模型单实例**；chat 串行 + 有界队列，双工（v1.x）按 `max_sessions`，不支持就 `busy.model_busy`。
- 显存预算不够时**拒绝并列出可卸载项**，默认不自动驱逐；**强制加载每次都要确认、不记忆**。
- 空闲卸载按加载方式：预热 / 显式加载 0（不卸）、按需 10 min、embedding 常驻；
  手动卸载随时可用（使用中二次确认）。状态机、队列与预算细节见施工文档。

**本地双工（2026-11-18 延后）**

- **v1.0 不做本地双工**：`vllm_omni` backend、本地双工 worker 与相关 CI 全部延后到 v1.x；
  下面的技术事实保留作选型依据，不删除。
- 延后理由：没有开源模型同时满足「真双工 + 工具 + 中文 + 可用硬件」。这一条比「先跑起来」重要——
  双工真正的价值是记忆与工具跑通，而那部分在云端适配器里就能验证。

**以下为选型事实（保留）**

- 运行时用 vLLM-Omni；当前支持 MiniCPM-o 4.5 / Qwen3-Omni / Nemotron VoiceChat。
- **音频优先**：vLLM-Omni 原生双工不支持纯文本流式输入（`input.text.append` →
  `native_text_append_unsupported`；`response.create` 要求 committed audio；`conversation.item.create`
  的 `input_text` 只进历史）。文本聊天走本地 chat 模型。
- 双工内核按**模型能力声明**处理输入：本地适配层声明 audio-only；OpenAI Realtime 可声明 text-only。
  不按模型名硬编码。
- **真双工与工具不是同一件事**（2026-11-17 核实）：
  - **MiniCPM-o 4.5**：vLLM-Omni capability `implementation_level = model_native_duplex`，真双工；
    多会话默认 `max_sessions: 16`；但 `tool_mode = none`，**不支持工具**。
  - **Qwen3-Omni**：有工具（declared tools），但 vLLM-Omni 的 `qwen3_omni_duplex.yaml` 明确写
    「Concurrent input / interruptible VAD turns; not native streaming input KV」——它是
    **并发输入 + 可打断的 VAD 轮次**，不是原生流式双工，「模拟全双工」v1.x no。
  - **Nemotron VoiceChat**：capability 表宣称 `model_native_duplex` + tools，但集成在 follow-up PR
    里，尚未按 plugin contract 落地；语言 / 显存 / 多会话待核实。
  - **PersonaPlex / Haru-4B**：native duplex；PersonaPlex 无工具，Haru-4B 工具能力未核实。
  - **MiniCPM-duplex**（thunlp/duplex-model）：2024 的**文本**双工研究原型（MiniCPM-2.4B，
    WebSocket demo），不是音频全双工，也无生产维护，不建议作为 v1 运行时。
- **多会话**：`session.update` 支持 per-session `instructions` / `voice` / `ref_audio`；
  MiniCPM-o 4.5 默认 `max_sessions: 16`。一个模型实例可承载多个角色会话（人格靠 instructions，
  音色靠 voice / ref_audio）；不支持多会话的模型 v1 不排队，直接 `model_busy`。
- **推荐 + 开放**（2026-11-18 起降级为「备选记录」）：**MiniCPM-o 4.5 不再是 v1 推荐项**，
  仅作为 v1.x 本地双工的候选；**Gander / Realtime-Venus 同为备选**：
  - **Gander**（腾讯混元，Apache-2.0，基于 MiniCPM-o 4.5）：真双工 omni agent，Cerebellum-Brain +
    异步 agent loop；它是**系统级研究发布**（小脑 + 外部 brain + agent loop），不是单个可直接加载的
    模型；小脑能否由 vLLM-Omni 加载未验证；工具通过外部 brain 委托，不是模型内联工具。未验证。
  - **Realtime-Venus**（蚂蚁 + 清华，Apache-2.0，两个 9B，基于 MiniCPM-o 4.5）：真双工 +
    异步 delegation；SGLang-Omni 已给 `--variant session --enable-realtime` 的 cookbook；
    vLLM-Omni 是否可直接加载未验证。要稳定接入建议加 **SGLang-Omni backend**
    （它要求 Python `<3.13`，需另一个隔离运行时）。未验证。
- 工具调用走协议：模型发 function call → `response.function_call_arguments.done` → 客户端回
  `function_call_output`；已发出的音频收不回（见 §4.28 硬约束 3）。

**双工适配（2026-11-17 定，**本地 vLLM-Omni 语义，v1.x 参考**；云端见 §4.28）**

- 后端事件先收敛成 **Aris 内核事件**，业务层不出现后端事件名。
- **播放确认是唯一真相**：播放端每 50 ms 上报累计 `played_ms`，历史与 transcript 以
  `history_committed` 为准，不边收边记。
- **打断顺序固定**：停播 → 取最终位置 → cancel → truncate → clear；截断后的内容不再注入给其他角色。
- **重连走 resume**；`expired` / `resync_required` 新建会话并明确告知上下文已断。
- 能力差异一律按 `capabilities` 分支（能否打断 / 能否 truncate / 有无工具 / 输入模式）。
- `full_duplex.toml` 的 `playback_lag_limit_ms` 默认 3000，动作固定为「暂停新回复」（v1.x；双工走云端后不属于 inference）。
- 事件映射、时序、resume 分支与错误处理见施工文档。

**embedding（已定）**

- **全做**：统一进本地模型体系 + 重写 store 侧 + 换模型；embedding 作为本地模型的一种，
  下载 / 加载 / 删除 / 设备 / 后端由本地模型体系管理。
- **推荐默认**：`ibm-granite/granite-embedding-97m-multilingual-r2`（97M / 384 维 / 32K / Apache-2.0）；
  **Bekko a25m 不再推荐（推荐 Granite R2；不是写死在代码里的唯一模型，可用户更换）**；`granite-embedding-311m-multilingual-r2` 的 Matryoshka@384 作为质量档。
- **模型可由用户自行更换**；Aris 只提供推荐清单，不锁死单一模型。
- **旧库**：**本机之前那些直接删**；**切换到 Granite R2 时旧库直接删表重建**（当前只有测试数据，本次不跑）；
  **迁移方法（库绑模型身份 + 影子表重建 + 原子切换）保留**，正式数据 / 换机 / 换 embedding 时再用；
  **从旧版本向新版本的迁移兼容性 `v1.0.0`（含）之后才保证**，pre-1.0 不用管。
- **执行位置**：原则仍是「按 backend 能力 + 配置」，但 **v1 实际只能走独立 worker**——主进程 3.15
  没有 `onnxruntime` / `openvino` 的 wheel。配置项保留（将来在 worker 内换后端），不假装主进程可跑。
- **provider 两类**：`local`（inference worker，onnx_runtime 为主、openvino 可选）与 `remote`
  （OpenAI 兼容 HTTP，走标准 provider 接入流）。
- **取消「冷侧 BGE-M3」这个架构概念**（2026-11-17 定）：它只是 remote embedding provider 的一个实例，
  v1 保留接口、默认不启用。**「检索结果少于 8 条就隐藏」**——
  这是 memory / knowledge 的注入与展示规则，阈值到那两个模块施工时对齐，不在 inference 里做。
- **query / document 前缀与 pooling 由 artifact 声明**（Granite 无前缀 + CLS；BGE 系要 `query: ` +
  CLS），**不按模型名硬编码**。
- **批大小 / 线程**进 `inference.toml`；CPU 线程默认取核数一半、上限 8。
- **预热失败降级**：embedding 起不来时，检索与记忆写入降级并记 error，不让 serve 整体挂掉。
- 多后端 / 多模型 / 维度管理 / 重索引 / 现有 384 维数据迁移都在重写范围内；具体方案见
  `docs/process/v1/S5-local-inference.md` §8 / §13。

**硬件与验证（事实）**

- v1 本地推理只保证 Linux x86_64；移动端一律禁本地；Windows / macOS 本地推理 v1.1。
- **v1.0 本地只做 chat / embedding / decision**：三者都能在 CPU 上跑（llama.cpp / ONNX Runtime），
  本机可验证；性能另测。**本地双工整体延后 v1.x**（§4.28），原「无 GPU 只能 mock / 契约测试」的验收口径
  随 v1.x 再启用；当前开发机 AMD R7 240 无 CUDA 这一事实保留，供将来选型参考。
- 本地 chat 的模型能力（是否支持工具 / 视觉 / 思考）由模型元信息与运行时探针决定，不按文件名猜；
  决策模型必须带 decision 元数据，普通 chat 权重不能顶替（§4.12）。

**页面**：WebUI 单开一页（第 9 项），界面由开发者设计；区块 / 字段 / 交互见
`docs/process/v1/S5-local-inference.md` §11。
页面经总线调用本地模型服务；模块名、服务名与数据模型见 S5 文档 §3–§15。

**施工细节**：协议帧与消息族、运行时安装 / 蓝绿切换、调度状态机与预算、双工事件映射与时序、
DoD 与任务拆解全在 `docs/process/v1/S5-local-inference.md`（批次编号已定：S5）。

### §4.6 embedding 外联

- **v1 不做独立 TTS / STT（2026-11-11 定）**：语音链路整体留到语音批次；v1 的音频只作为多模态内容块
  （模型直接收发音频，见 §4.3）或**双工模型自带能力**（双工 v1.x，§4.28），**不建 TTS / STT 提供商、
  不在统一连接页留空分类**。
- **embedding** 按能力注册表做「本地 / 外联」适配；密钥与端点进统一连接页。
  TTS / STT 的同类适配随语音批次再做。
- **2026-11-16 追加**：embedding 全量大改（统一进本地模型体系 + 重写 store 侧 + 换模型，
  模型可由用户更换、Aris 只给推荐），见 §4.29；本节的「后端可选 / 默认模型 A/B」仍适用，
  具体模型清单、维度与迁移方案见 `docs/process/v1/S5-local-inference.md` §8。
- 与多模态的关系：模型能直接收发音频时走内容块；v1 不接独立 TTS / STT。
- embedding 同时服务记忆与知识库；支持本地模型与外联接口。
- **移动设备默认禁止运行本地模型（2026-11-06 定）**：启动时集中探测一次运行平台
  （`infra/platform.py`；命中任一即视为移动设备：`sys.platform == "android"`、
  `sys.prefix` / `PREFIX` 含 `com.termux`、存在 `ANDROID_ROOT`）。命中后**所有本地推理一律关闭**：
  本地 embedding / 本地 STT / 本地 TTS / 将来的本地 LLM 全部不可选，只能走外联；
  设置页把「本地」选项置灰并写明原因。
  - 这不是「性能差一点的建议」，而是**依赖装不上**：OpenVINO / ONNX Runtime 的 aarch64 wheel 是
    glibc 构建（Termux 是 bionic），iOS / HarmonyOS 连 Python 运行时都没有。因此**不提供**
    「我知道风险，强制开启」的开关——开了也只会运行时报错。
  - 探测结果只作**能力闸门**，不写配置、不落盘（换机 / 换环境重算，符合「不把已验证状态存进库」）。
  - 不受影响：外联 embedding / 外联 LLM / `memory-lite`（SQLite + FTS5，不含模型）。
    移动端 v1 是瘦客户端（见 §4.7 末），本地不做推理。
  - 将来若真要在移动端跑本地模型（v1.x 以后），必须先有可用的 wheel 与实测机，再改这条闸门。
- **本地 embedding 的运行后端要可选（2026-11-01 定）**：现状写死 OpenVINO CPU 不礼貌——
  用户可能 CPU 不足而 GPU / NPU 有余。后端至少覆盖 ONNX Runtime / OpenVINO / CUDA(torch) 一类，
  按设备选；写死的只是「我们测试过的默认组合」，随 Aris 整体更新，用户可切换。
- **跨平台口径（2026-11-08 定）**：「多平台」先指**硬件后端**（CPU / GPU / NPU，ONNX / OpenVINO / CUDA），
  不是软件平台。**v1 只保证 Linux x86_64 的本地推理可用**；Windows / macOS 先保证「能装能跑外联」，
  本地推理随打包到 v1.1；v1.2 才是项目的基本完全体。移动端仍按上面的闸门禁用本地推理。
- **embedding 推荐默认改为 Granite R2（2026-11-17 定）**：
  - 默认推荐 `ibm-granite/granite-embedding-97m-multilingual-r2`（97M / 384 维 / 32K（论文摘要与
    MTEB 页有 8,192 口径，待实测确认）/ Apache-2.0 / MTEB ML Retrieval 60.3；官方带 ONNX + OpenVINO 产物）。
  - **Bekko a25m 不再推荐（推荐 Granite R2；不是写死在代码里的唯一模型，可用户更换）**（从推荐清单移除；已建库仍按「库绑模型身份 + 影子表重建」迁移）。
  - 质量档：`granite-embedding-311m-multilingual-r2` 用 Matryoshka 截到 384 维（311M / 768 原生 /
    32K / Apache-2.0 / ML Retrieval ~65.0），比 97M 高约 4.7 分，代价约 3 倍算力。
  - 同尺寸更好的替代：`harrier-oss-v1-270m`（270M / 640 维 / ML 66.4 / MIT）质量更高，但**维度不同**，
    要新表 / 迁移；`jina-embeddings-v5-text-nano` 是 CC-BY-NC，许可证不合适；`Qwen3-Embedding-0.6B`
    CPU 太慢，暂不推荐。
  - 实现注意：Granite 是 ModernBERT + CLS pooling，不是 Bekko 的 mean pooling；ONNX Runtime fp32
    在 CPU 上通常比 PyTorch 快；OpenVINO 在 AMD CPU 上未必有优势，且 `optimum-intel` 当前可能把
    `transformers` 钉在 `<4.58`，与现有栈冲突——优先走 **raw ONNX Runtime**（cp314 友好）或独立
    embedding worker，别把主 venv 搞坏。S5 / embedding 大改时实测再定。
  - **旧库处理（2026-11-17 定）**：现有 embedding 库只有测试数据，切换到 Granite R2 时**直接删除、
    不做迁移**；迁移方法保留（正式数据 / 换机时再用），本机不跑。
- **PostgreSQL 不彻底写死（2026-11-01 定）**：内置便携版仍锁定并校验一个我们测试过的版本（随 Aris 更新），
  但允许指向**外部 PG**；外部与内置走同一套连接、迁移与备份口径。
- **首次启动不做任何初始化（2026-11-01 定）**：首次启动时既没有 LLM 连接、也没有 embedding
  （云端或本地）、也没有 memory / knowledge 库，所以**什么都不初始化**，全部**用到时才初始化**
  （建提供商 → 初始化连接；选 embedding → 初始化后端；建记忆库 / 知识库 → 建表）。
  用户真正创建这些时的**建议默认**（不是启动默认）：LLM 云端（我们只支持云）、embedding 云端、
  存储本地（PG / SQLite 视选择）。

