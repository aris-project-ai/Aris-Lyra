# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 更名

- **项目对外名从 `Aris Project` 改为 `Aris Lyra`**：`aris` 命令、`import aris`、`ARIS_` 前缀与 `<data>` 布局均不变。
- 发行包名 `aris-project` → **`aris-lyra`**，安装路径与产物名一并同步。
- 安装态数据目录 `~/.aris-project` → **`~/.aris-lyra`**（不做旧目录兼容：目前还没有发布过包安装）。

### 新增

- **微信 ClawBot 消息平台**：个人微信单聊，扫码登录绑定本人，文本收发（语音云端转写文本，缺转写给占位）；CLI `aris platforms login <账号 id>` 与 `aris platforms status`，WebUI 消息平台页登录。图片 / 视频 / 文件 / 群聊 / 引用等暂不支持。
- **消息平台 `/#` 指令**：`/#help`、`/#new-s`、`/#new`、`/#model` 直答且不进会话历史；`/#model` 列允许模型（序号 + 可达性 + `provider/model`），可用序号或 `provider/model` 会话级切换。
- **消息平台的别名链路**：入站消息能识别私聊（`m.direct` 标记与只有两人的房间）并回填显示名；
  模型调用 `send_message` 时可以用「平台短名·名称」形式的别名指定目标房间；
  收到入群邀请自动加入，图片消息自动下载后交给模型。

### 改进

- **pgvector 升级到 1.0.0**（PostgreSQL 仍为 19）：带过滤条件的向量检索会补足请求的条数，
  不再因为候选被过滤掉而返回不足。
- **pgvector 升级自动完成**：数据库未运行时，下次启动会重新编译并把已有数据库里的扩展升到新版本；
  数据库正在运行时会提示先执行 `aris db stop`。

### 修复

- **消息平台收不到也发不出**：同步循环启动即报错、入站消息无人处理的问题已修复；
  别名簿现在随同步到的房间自动重建，`send_message` 能找到目标。
- `aris store info` / `aris store embed` 在本地推理未启用或未配置时不再崩溃，改为给出可操作的提示。
- 「界面内重启」在行为 / 工具模块启动失败时仍然可用。
- 备份恢复到不一致版本时的兼容性判断，不再漏掉聊天历史与消息平台的数据表。

### 升级注意

- **首次启动会升级 pgvector**（约 30 秒）：需要机器上有 `git` / `make` / `gcc` 并能联网取源码。
  升级前请先停掉正在运行的 Aris 与数据库（`aris db stop`），否则会提示先停库。
  已有数据与索引原地保留，不需要重建。
- 不再提供 `embedding-legacy` 依赖组；本地模型运行时统一由 `aris inference runtime install` 装进数据目录。

## [0.8.0] - 2026-12-24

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
