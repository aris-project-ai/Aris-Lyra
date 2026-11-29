# 变更记录

> 面向**使用者**：写可见变化与操作影响，不写内部重构细节。
> 本文件只保留 `[Unreleased]` 与**当前最新版本**两段；历史版本在 `changelogs/<版本>.md`。
> 发版时用 `bash scripts/bump-version.sh` 自动归档上一版并切出新版本段（`scripts/changelog.py`），
> 不要手工搬移。

## [Unreleased]

### 新增

- `aris web password set|clear`，以及 WebUI 设置页「修改密码」（保存后强制登出）。

### 改进

### 修复

- **WebUI 登录密码不再明文存储**：改为 scrypt 哈希（`ARIS_WEBUI_PASSWORD_HASH`）。
  旧配置的明文 `ARIS_WEBUI_PASSWORD` 仍可登录，但启动时会提示迁移——**该兼容项将在未来版本移除**。
- 「提供商 → 同步模型」在缺少 API key 时不再报 Internal Server Error，改为显示可读提示。
- 知识库页与备份页在数据库未运行时不再卡数秒（零成本预检 + 清单缓存）。

### 升级注意

- 建议执行一次 `aris web password set`，把明文密码迁成哈希。

## [0.5.4] - 2026-11-30

### 新增

### 改进

- **数据库连接改为连接池**：借出超时 5 秒，PG 挂掉时不再干等 30 秒；
  数据库不可用统一提示「执行 `aris db start`」，不再暴露内部连接串。
- **便携 PostgreSQL 搬家后能自愈**：`<data>/` 换位置后检测到二进制里的旧路径失效，
  自动重新获取可重建的 `<data>/pg`，业务数据 `<data>/pgdata` 不动。
- 外部 PostgreSQL 备份改走 `pg_dump`，版本不匹配时明确提示「数据库未备份」。

### 修复

### 升级注意
