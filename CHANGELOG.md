# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 新增

- **记忆系统（AMS）**：每个角色一份独立记忆库，支持 PostgreSQL + pgvector（full）与 SQLite（lite）两种后端；
  事件抽取、事实与人物卡、两周记、大会话时间轴、角色笔记、上下文注入。
- **角色系统**：角色是「有历史的人」——人设 `prompt.md` + 配置 `character.toml`，支持创建、改名、改人设、
  绑定记忆库与模型、软删除与回收站。
- **管理入口**：`aris memory …` / `aris character …` CLI；WebUI 的记忆页（事件 / 人物 / 统计 / 笔记 / More）、
  历史页（小会话 / 大会话）、角色页。
- **多角色同时运行**：每个角色独立会话与串行队列，记忆 / 笔记 / 维护状态互不串。
- **记忆库运维**：新建库、库级快照、full ↔ lite 互转、换 embedding 的影子表重建。

### 改进

- WebUI 的 HTTP 请求日志只保留警告与失败，成功请求降到调试级。
- 密钥集中在 `secrets.toml` 按用途分组读取，不再注入进程环境；新增 `--secrets-overlay` 调试覆盖。
- 决策模型的超时改为配置项（默认 60 秒）。
- 工具可按本轮上下文决定是否展示（未初始化记忆库时不再摆出记忆工具）。

### 修复

- 维护运行作用域与两周记节流 / 冷却按角色隔离。
- lite 记忆库连接可跨线程使用。
- full + lite 混合列库不再因时间类型不同而崩溃。
- `aris character purge` 子命令被父级默认值覆盖。
- 检索补上查询向量，关键词通路同时覆盖事件。
- 抽取时写入原文语义块；重跑不重复。
- 注入在未传库时按角色绑定解析。

### 升级注意

- **`secrets.toml` 结构不兼容**：旧的环境变量式平铺键不再读取。改为
  `[llm.<提供方 id>] api_key`、`[platform.<账号 id>] access_token / password`、
  `[search.<引擎 id>] api_key`、`[webui] password_hash / hmac_secret`；
  调试可用 `aris --secrets-overlay <path> …` 临时覆盖。
- `providers.toml` / `platforms.toml` / `search_engines.toml` 不再有 `api_key_env` / `access_token_env` 字段。
- 角色目录为 `prompt.md` + `character.toml`；记忆库按角色绑定，未绑定即 `uninitialized`（不是错误）。

## [0.6.4] - 2026-12-07

### 新增

- **消息平台（Matrix）**：Aris 现在可以接入 Matrix 聊天平台——支持密码或访问令牌登录、
  断线自动重连、离线消息回放、图片接收；界面在「消息平台」页管理连接（新建 / 编辑 / 删除 / 启停）。
- **配置管理**：设置页新增「配置管理」，可在界面新建 / 切换 / 重命名 / 删除配置档。
- **设置页搜索与条件显隐**：配置项可搜索过滤；相关开关打开时才出现的项目现在会正确显示。
- **MCP 页**：显示已配置 server 的连接状态与工具数量（此前按钮是灰的）。

### 改进

- 侧栏「登录密码」并入设置页「安全」标签。
- 语言与日志级别改为下拉选择。
- 消息发送统一经 `send_message` 工具：模型可以主动在多个聊天之间发消息。

### 改进

### 修复

### 升级注意
