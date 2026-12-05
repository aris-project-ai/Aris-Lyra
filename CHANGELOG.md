# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 新增

### 改进

### 修复

### 升级注意

## [0.6.2] - 2026-12-05

### 新增

- **多模态消息**：消息现在支持图片内容块——图片原样保存在数据目录，
  发给模型时按其能力自动选择「原生发图 / 转述成文字 / 占位符」；
  可在配置中改为直接发送原图（默认发送压缩预览：最长边 1280、小于 512 KiB）。
- **会话与消息持久化**：对话历史落 PostgreSQL，崩溃或重启后当前会话可从数据库恢复；
  另有 JSONL 完整留档（含工具调用明细），提供 `aris chat reindex` 从留档重建数据库。
- **入站管线**：多条消息自动合并处理（密集消息省请求）；回复进行中到达的新消息排队不打断；
  积压过多时自动丢弃最旧消息并留摘要提示，不拒收新消息。
- **时间感知**：相邻消息间隔较大时自动在上下文中插入当前时间行（默认关闭，可配置）。
- **维护命令**：新增 `aris chat reindex`，从 JSONL 留档重建会话数据库（含损坏行跳过与反向补写）。

### 改进

- 会话空闲超过设定时长（默认 24 小时）自动轮换新会话，旧会话保留可查。
- 新增 `/#new-s`（强制新会话）指令；`/#new` 与 `/#model` 已识别但提示暂未就绪。

### 修复

- 思考链内容已持久化但严格不参与检索与摘要。


### 新增（续）

- **providers.toml 新 schema（破坏性）**：provider 收成一层「连接」——协议在 provider 层
  （`api_format`），模型引用统一 `provider/model`（模型 id 可含 `/`），id 创建后不可改；
  fallback 只保留顶层一条链 `fallback_models`（完整引用、有序）。
- **CLI 拆分**：`aris` 命令域拆入 `aris/cli/` 包（对使用者无感，入口不变）。
- **决策模型适配器**：`systemone`（TypeSafe）与 `openai_decisions`（OpenAI）两类决策协议，
  输出概率分布归一；决策不是 LLM、不参与对话 fallback。
- **工具执行可控**：每工具统一超时（默认 120 s）与结果截断（默认 20000 字符）；
  统一 `ToolResult`（出错不炸整轮）；并行执行实验性（`tool_call_concurrency`，默认串行）；
  eager 模式配置（默认 `native`）。
- **思考链回传**：模型思考内容落库并按响应驱动协议续接（DeepSeek 系口径）。
- **三协议适配器**：openai_chat / openai_responses / anthropic_messages 统一适配层。

### 改进（续）

- `aris llm list` 标注 `[默认]` / `[降级 N]`；`aris doctor` 附 LLM 配置摘要。
- `aris llm fetch` 移除 models.dev 依赖；删除提供方前扫描引用（被引用即拒）。
- 引擎不再使用 OpenAI SDK 内建重试，重试与降级全部由引擎按总预算控制。

### 升级注意（S7 破坏性变更）

- **旧 `providers.toml` 不自动迁移**：启动即报错并打印新格式示例，请手工改写
  （`transport` / 每模型 `formats` / 模型级 `fallback_models` / `default_provider_order` 已删除）。

### 其他升级注意

- 旧的 `data/logs/YYYY-MM-DD/chat.log` 对话日志不再导入新存储（v1.0.0 前不承诺迁移）。
- 新增依赖 `pillow`（图片预处理），更新后请执行一次 `uv sync`。
