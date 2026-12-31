# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 新增

### 改进

- **beta 发布通道**：`0.8.1.1` 以 beta 候选版进入 `main`，包含消息平台对话、记忆与角色、知识库首期、按需启动与技能导入；完整测试覆盖 PostgreSQL 与 embedding。

### 修复

### 升级注意

## [0.8.1] - 2026-12-31

### 新增

- **从 zip 导入技能**：`aris skills import <zip> [--yes]`（另有 `skills list` / `delete`），内置技能与用户技能分层；同名拒绝、解压后限额、路径安全校验与原子落盘；导入前提示 `tools.py` 会在进程内执行。
- **WebUI 数据库诊断与便携安装按钮**：优先使用系统 PostgreSQL；系统版本 / pgvector 不满足或未装系统 PG 时显示可操作提示与「安装便携版」按钮，不自动下载、不动 `pgdata`。

### 改进

- `on_demand` 与 `lazy` 共用首次使用闸门：启动期未拉起 PG 时，运行期首次使用自动后台启动并排队等待，不需重启。
- `aris serve --dry-run` 与启动清单区分「待用」态；WebUI 在 PG 未起时可正常打开并按降级口径运行。

### 修复

### 升级注意
