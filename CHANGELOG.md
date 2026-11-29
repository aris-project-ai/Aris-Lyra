# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 新增

- **多配置档**：`aris config profile list|use|new|rename|rm`。每档一套独立配置
  （聊天 / 搜索 / 记忆 / 知识库等），默认档 `normalconfig` 固定不可删；
  服务端口、密钥、提供商、MCP 连接仍全局共用。切换后需重启生效。

### 改进

### 修复

### 升级注意

## [0.5.2] - 2026-11-29

### 新增

- **CLI 支持中英双语**：`aris info` / `doctor` / 各子命令帮助与提示跟随 `settings.toml` 的
  `language`（`auto` / `zh-CN` / `en`），也可用 `ARIS_LANGUAGE` 临时覆盖。
- **可开关的 agent 工具**：`tools.toml` 的 `[disabled].tools` 可停用指定工具；
  停用的工具不再出现在模型工具面，也不会被执行。`aris tools list [--json]` 显示状态与来源。
- **备份与恢复**：`aris backup create|list|restore|delete|verify`，以及 WebUI 侧栏「备份」页
  （列表 / 新建 / 恢复 / 下载 / 删除）。默认排除可重建内容（便携 PG、模型、各类缓存），
  `--full` 才打全量；恢复前自动留快照，恢复后自检失败会自动回滚。
- **WebUI 全新外壳**：Dashboard / Chat 双视图、可折叠侧栏（手机为抽屉）、深浅色跟随系统
  并可在侧栏切换、6 种强调色 + 自定义取色。
- 新增「备份」「关于」页面；`/chat` 先落空壳（对话渲染随后续版本）。

### 改进

- 配置项元数据集中化：设置页 / CLI / 文档共用同一份字段事实（为后续设置页铺路）。
- `aris serve` 支持 `fatal` / `required` / `optional` 三档与 `ok` / `degraded` / `failed` / `skipped`
  四态；WebUI 端口被占会自动向上顺延并写 `<data>/state/webui.json`。
- 服务缺失按「模块没装 / 装了却缺」分级：前者静默降级，后者直接报错，不再把装配 bug 藏起来。
- WebUI 样式换成 Tailwind CSS v4 + daisyUI 5，产物入库，不装 Node 也能运行。

### 修复

- 同一秒内连续备份不再互相覆盖（此前恢复前快照会顶掉要恢复的包）。
- 重复注册同一服务不再刷警告。

### 升级注意

- 首次启动会播种新的 `backup.toml` / `tools.toml`；已有配置不会被覆盖。
- 备份默认不含 `pg` / `bin` / `models` 与各类缓存，换机后首次启动会自动重新获取。
