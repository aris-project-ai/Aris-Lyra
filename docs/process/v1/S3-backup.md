# S3 备份与恢复

> 状态：进行中（2026-11-30 起；完成后标「已完成」，`v1.0.0` 大体完成、`S14` 前再移入 `docs/archive/`）
> 契约：`docs/process/v1.0.0-plan.md` §3.4（备份与恢复）+ §4.19（跨版本判定）
> 代码入口：`src/aris/backup/`、`src/aris/webui/routes/backup.py`、`cli.py` 的 `backup` 子命令
> 事实查看：`aris backup list`、`/backup` 页面、`aris modules list`

## 1. 一句话

把 `<data>/` 打成一个带 manifest 的 `tar.zst` 包，能完整恢复、能校验、能列清单；
这是 S4 配置档迁移的唯一退路。CLI 与 WebUI 同步提供。

## 2. 已定实现（2026-11-30）

| 决策 | 结论 |
|---|---|
| 冻结机制 | 发 `system.freeze` / `system.thaw` 事件；**当前无订阅者**，将来 memory / platforms 自行 drain。备份时先停库（便携实例）确保 pgdata 一致 |
| `--force` | 只允许**备份**在数据库运行时硬打（可能不一致，明确告知）；**恢复永远拒绝运行态** |
| 压缩 | 优先 `zstd -3`；机器无 `zstd` 自动退 `.tar.gz`；manifest 记 `compression` |
| 外部 PG | S3 只做便携 PG（停库打包 `pgdata/`）；`pg_dump` 分支留 S5 |
| WebUI | 与 CLI 同批做：列表 / 新建（含 full 开关）/ 恢复 / 下载 / 删除 |

## 3. 默认排除（可重建内容）

`pg` / `bin` / `models` / `pg-pkgs` / `pg-root` / `.uv-cache` / `.npm-cache` /
`.pnpm-store` / `.pnpm-home` / `preview`；`--full` 才全量。备份目录自身与
`*.part` / `*.tmp` 永远排除。

> 实测：真实 `<data>/` 排除前 2.1G / 85 s，排除后 **10MB / 1.9 s**。

## 4. 目录结构

```text
src/aris/backup/
├── __init__.py        # register()：provide backup.create/list/restore/delete/verify/dir
├── models.py          # BackupInfo / Manifest / BackupResult / RestoreResult / BackupError
├── manifest.py        # manifest 读写 + §4.19 版本判定（check_versions）
├── archive.py         # tar + zstd/gz 流式打包解包、排除规则、无进展检测
└── service.py         # 冻结 → 停库 → 打包 → 起库 → thaw；恢复前快照 + 自检 + 回滚

src/aris/webui/routes/backup.py   # /backup 页面与 create/delete/restore/download 路由
src/aris/webui/templates/backup.html
src/aris/seed/config/backup.toml  # backup_dir / compression / timeout_seconds
tests/test_backup.py              # 19 条：打包、排除、manifest、恢复、回滚、版本判定
docs/process/v1/S3-backup.md
```

## 5. 任务与验收

- [x] `archive.py`：流式 tar + zstd/gz、排除规则、110 s 无进展判卡死、sha256
- [x] `manifest.py`：字段校验 + §4.19 三字段判定（format 新→拒绝、schema 高→拒绝、app 不同→警告）
- [x] `service.py`：create（停库/force）、list、restore（快照 + 原子替换 + 自检 + 回滚）、delete、verify
- [x] 总线服务 `backup.*` + 模块开关 `backup`（默认开）
- [x] CLI `aris backup create|list|restore|delete|verify`
- [x] WebUI `/backup` 页（列表 / 新建 / 恢复两次确认 / 下载 / 删除）
- [x] `tests/test_backup.py` 19 条

| # | 判据 |
|---|---|
| 1 | 真实 `<data>/` 备份 → 恢复 → 内容一致（CLI 与页面各走一次） |
| 2 | 恢复前自动快照；自检失败自动回滚 |
| 3 | `--full` 包含可重建内容，默认排除；manifest 记录 `full` / `excluded` |
| 4 | 数据库运行中备份默认拒绝、`--force` 放行；恢复永远拒绝 |
| 5 | `bash scripts/check.sh` 全绿 |

## 6. 已知坑

- **同秒重名会覆盖**：恢复前快照与刚打的包常落在同一秒 → 已加 `-2`/`-3` 后缀去重。
- **解包必须先落临时目录再整体替换**：直接解到目标会污染现有数据（`extract_archive` 内部已处理）。
- **`<data>/` 里混着构建缓存**：`.uv-cache` 单独就 1.1G，必须进排除清单，否则包体失控。
- **tar 的 stderr 必须重定向到文件**：大目录写满管道会卡死。
- **不要对 `<data>/` 执行 `ruff --fix` 之类的批量改写 Python 文件**——本轮 `cli.py` 被误截断两次，教训是：改 `cli.py` 用 `edit` 单点替换，不用整文件重写。

## 7. 后续（不在 S3）

- S5：外部 PG 的 `pg_dump -Fc` / `pg_restore` 分支。
- S8：把 `/backup` 收进设置页导航（当前已在侧栏「设置」入口下）。
- S13：备份包在打包产物的路径约束（`<data>/backups` 不随安装）。
