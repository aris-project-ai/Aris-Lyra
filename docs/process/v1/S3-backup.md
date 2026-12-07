# S3 备份与恢复

> 状态：已完成（2026-12-02，发布 `alpha-v0.5.2`）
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
### §3.4 备份与恢复

**备份**

- 对象只有 `<data>/`；包 = `tar` + 元信息（manifest）。
- 格式：默认 **`.tar.zst`（zstd -3）**；兜底 `.tar.gz`；恢复同时支持两种。
- 默认**排除可重建内容** `pg/` `bin/` `models/`；前端开关「包含可重建内容」、CLI `--full` 才全量；
  manifest 记录是否 full，恢复时提示「可重建内容已排除，首次启动会自动重新获取」。
- 冻结：CMCB 事件 `system.freeze` / `system.thaw`；`emit` 同步执行，天然充当屏障。
- 安全停库（停服备份，**仅便携实例**；外部 PG 见下面「外部 PostgreSQL」）：
  1. freeze：各模块进入 drain，不再接新任务，**当前任务必须跑完**（如一批 embedding 的当前 chunk）；
  2. 等待所有写模块完成（进度条：从左往右扫的「不确定进度」+ 阶段文字「正在等待安全停止…」）；
  3. 关闭连接池 → `pg_ctl stop -m fast`；
  4. 流式 `tar -C <data>/ . | zstd -3 -T0`；
  5. `pg_ctl start` → 重建连接池 → `thaw`；
  6. 写 manifest、清理临时文件、报告路径与耗时。
- 超时（如 60 秒）→ 中止备份、解冻、报错，不静默强杀；停库或打包失败 → 回滚到「启动 PG + 解冻」。
- 触发入口：应用内（WebUI / GUI）可冻结；CLI 在应用未运行时直接打包（无需冻结）。
  **不引入 HTTP / 跨进程信号**；应用在跑时 CLI 提示改用应用内备份或先停应用（可加 `--force` 明确告知风险）。

**恢复**

- **完全覆盖**，不做增量（`pgdata` 与配置目录无法安全 merge）。
- 应用与 PG 必须已停止，运行中拒绝恢复。
- 恢复前自动打一份「恢复前快照」。
- 校验 manifest（版本字段、cfid、时间、用户备注、格式、是否 full）；**各版本字段的判定规则统一在 §4.19**，
  本节只负责校验动作本身。
- 警告：前端两次确认；CLI 输入 `y` 回车，`-y` 跳过交互。
- 目标路径按 `paths.py` 解析出的 `<data>/`，不硬编码。
- 不做备份包加密；manifest 不额外标注密钥（密钥就在 `secrets.toml` 里）。

**存放与清单（2026-11-01 定）**

- 位置：**`<data>/backups/`**——用 `paths` 解析出的数据目录拼，**不写死 `<data>/`**（数据目录可自定义，
  这是既有规则）；打包时自动排除该目录；可配 `backup_dir`。查证：Home Assistant、Immich、Gitea
  都把备份放在应用数据目录内并用界面管理；坏处是同盘不防盘坏，页面上要写明。
- 命名：`<app_version>-<YYYYMMDDTHHMMSSZ>-<cfid>.tar.zst`，旁车 `<同名>.sha256`。
- **不自动删除**（用户定）；页面显示占用大小，删除由用户手动操作。
- `manifest.json` 放归档根：`format_version` / `created_at` / `app_version` / `db_schema_version` /
  `platform`+`arch` / `cfid` / `full`+`excluded` / `compression` / `file_count`+`total_bytes` /
  `notes` / `contains_secrets` / `payload_sha256`。**不记录主机名**（隐私）。
- 超时：drain 60 s、`pg_ctl stop` 30 s、打包/解包无总超时但 **60 s 无进展判卡死**；超时一律中止并回滚。
- 恢复后**自检**：起 PG、`SELECT 1`、关键表存在、全部 TOML 可解析、`active` 指向存在的 cfid；
  失败自动回滚到"恢复前快照"。
- **WebUI 全流程**：列表（时间 / 大小 / 版本 / 是否 full / 备注）、新建（含 full 开关）、恢复（两次确认）、
  下载、删除；恢复完成后的**重载复用设置页那套机制**（重载配置 + 重启相关模块）。
- **跨版本恢复**：见 §4.19——新版本必须能恢复旧版本备份，除非在发布说明里明确声明最低兼容版本。

**外部 PostgreSQL（2026-11-03 定）**

- **结论：保留外部 PG 支持**。查证：Dify（`DB_HOST` / `DB_PORT`）、n8n（`DB_POSTGRESDB_HOST`）、
  RAGFlow（`POSTGRES_HOST` / `POSTGRES_PORT`）、Immich（`DB_HOSTNAME` / `DB_URL`）都允许指向外部实例
  ——这是自托管产品的通行做法。
- **绝不停、不打包别人的库**：外部 PG 下**不执行** `pg_ctl stop`、不碰对方的 `<data>/` 目录、不假设能停服。
- **备份改用逻辑导出**：`pg_dump -Fc` 导出到包根的 `db.dump`，manifest 记 `db_backup: pg_dump` +
  服务端主版本 + `pg_dump` 主版本；恢复走 `pg_restore --clean --if-exists` 到用户确认的目标库。
- **版本前提**：`pg_dump` 主版本必须 **≥ 服务端**；优先用用户配置的 PG 二进制目录（`ARIS_PG_BIN`，
  或外部实例自带的 bin）。拿不到匹配版本 → 退化为「不备份数据库」：manifest 记 `db_backup: none`，
  备份前后端与 CLI 都明确提示「数据库未备份，请自行处理」，**不静默放过**。
- 冻结 / 解冻（`system.freeze` / `system.thaw`）对两种实例都照常做，只跳过停库与打包 `pgdata/`。
- 恢复后自检：`SELECT 1` + 关键表存在 + 配置可解析；外部实例不做「起库 / 回滚快照」。

