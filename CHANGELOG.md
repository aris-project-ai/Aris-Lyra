# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 新增

### 改进

- **数据库连接改为连接池**：借出超时 5 秒，PG 挂掉时不再干等 30 秒；
  数据库不可用统一提示「执行 `aris db start`」，不再暴露内部连接串。
- **便携 PostgreSQL 搬家后能自愈**：`<data>/` 换位置后检测到二进制里的旧路径失效，
  自动重新获取可重建的 `<data>/pg`，业务数据 `<data>/pgdata` 不动。
- 外部 PostgreSQL 备份改走 `pg_dump`，版本不匹配时明确提示「数据库未备份」。

### 修复

### 升级注意

## [0.5.3] - 2026-11-30

### 新增

- **多配置档**：`aris config profile list|use|new|rename|rm`。每档一套独立配置
  （聊天 / 搜索 / 记忆 / 知识库等），默认档 `normalconfig` 固定不可删；
  服务端口、密钥、提供商、MCP 连接仍全局共用。切换后需重启生效。

### 改进

### 修复

### 升级注意
