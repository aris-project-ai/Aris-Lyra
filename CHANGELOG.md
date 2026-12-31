# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 新增

- **重资源三档启动策略**：`data/config/serve.toml` 的 `startup_mode` 支持 `always` / `on_demand`（默认）/ `lazy`，分别控制便携 PostgreSQL、本地 embedding 运行时与记忆的启动时机。全新数据目录且无消费者时 `aris serve` 不再下载便携 PG 或预热模型；有角色绑定 full 记忆库、知识库有文档或配置了消息平台账号时自动按需拉起。
- **lazy 首次使用排队**：`lazy` 下首次发消息会等待 PG 后台启动完成后自动回复，不阻塞消息热路径；启动失败时按角色级报错文案回执。

### 改进

- `aris serve --dry-run` 与启动清单区分「待用」态；WebUI 在 PG 未起时可正常打开并按降级口径运行。

### 修复

### 升级注意

## [0.8.0.1] - 2026-12-31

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
