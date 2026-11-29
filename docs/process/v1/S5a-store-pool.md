# S5a 存储总线化与连接池

> 状态：进行中（2026-11-30 起；完成后标「已完成」）
> 契约：`docs/process/v1.0.0-plan.md` §3.7（存储总线化 / 连接失效）+ §3.4「外部 PostgreSQL」
> 代码入口：`src/aris/store/pool.py`、`store/db.py`、`store/external.py`、`store/bootstrap.py`
> 事实查看：`aris db status`、`aris doctor`、`aris services list`（`store.ready` / `store.pool_close`）

## 1. 一句话

把「每次新建裸连接」换成**进程级连接池**，失败统一成 `StoreUnavailable`；
顺手补上外部 PG 的 `pg_dump` 分支，并修掉便携 PG 搬家后起不来的真实缺陷。
**S5b（`inference` + Granite R2）不在本批**。

## 2. 已定实现

| 项 | 结论 |
|---|---|
| 借出超时 | **5 秒**（psycopg 默认 30 秒，PG 挂掉时调用方干等不可接受） |
| `store.ready` | **2 秒** + `SELECT 1`，**只回 bool、不抛异常** |
| checkout 检查 | `check=ConnectionPool.check_connection`，借出前发一次空查询 |
| pgvector 适配器 | 在池的 `configure` 回调里注册一次（每连接） |
| `store.connect` | **池借还的上下文管理器**；调用方不再 `closing(...)` |
| 失败 | 统一 `StoreUnavailable`，固定文案 + `aris db start` 提示，**不带 DSN / 路径** |
| 关池 | `store.pool_close`；备份流程「关池 → 停库」用；`close(timeout=2)` 防退出期析构报错 |
| 外部 PG | `is_external()` 判定；`pg_dump -Fc` 导出到包根 `db.dump`；版本不匹配退化为「不备份」并明示 |

## 3. 实测数据

| 场景 | 结果 |
|---|---|
| PG 未运行：`ready()` | `False`，约 2.26s（= 超时上限） |
| PG 未运行：借连接 | `StoreUnavailable`，文案不含 DSN，含 `aris db start` |
| PG 运行：首次借出 | 0.086s |
| PG 运行：后续借出 | **0.001s**（复用连接，池的价值） |
| PG 运行：`ready` 首次 | 1.71s（含建连） |
| PG 运行：`ready` 再次 | 0.001s |

## 4. 顺带修的真实缺陷

**便携 PG 搬家后起不来**：conda 打包的 `postgres` 把编译期前缀烧进了二进制
（`--with-system-tzdata`、`-rpath`）。`<data>/` 从一个路径搬到另一个路径后：

- `postgres --version` **正常**（它不读时区库）→ 旧的 `probe_runnable()` 检查不出来；
- 真正启动时报 `could not open directory .../share/zoneinfo`。

新增 `probe_relocatable()`：扫二进制里烧进去的 `/share/zoneinfo` 路径，验证它是否还在；
不在则 `_start()` / `aris db init` 都触发 `bootstrap_env(force=True)` 重取（只删可重建的
`<data>/pg`，**`<data>/pgdata` 绝不碰**）。

> 本次实测：从旧路径 `Project-Aris` 搬到 `Aris-Project` 后正是这个症状；
> 修复后重取成功、`pgdata` 66MB 业务数据完好。

**网络不可达时的提示**：conda 只给一串 `Timeout`，改成可操作文案（检查网络 / 配 `[mirror]` /
数据目录未受影响 / 装好后重跑 `aris db init`）。

## 5. 目录结构

```text
src/aris/store/
├── pool.py          # 新增：进程级池、connection() 上下文、ready()、close_pool()
├── external.py      # 新增：is_external / dump_external / restore_external / manifest_fields
├── db.py            # 不变（底层 connect 供池的 configure 与工具用）
├── conf.py          # 改：pool_min / pool_max / pool_timeout
└── bootstrap.py     # 改：probe_relocatable()、网络失败可操作提示
src/aris/__init__.py ... store/__init__.py   # 改：store.connect 走池；新增 store.ready / store.pool_close
src/aris/knowledge/service.py                # 改：不再 closing(call("store.connect"))
src/aris/backup/service.py                   # 改：停库前关池；外部 PG 走 pg_dump 分支
tests/test_store_pool.py                     # 新增 10 条
```

## 6. 验收

- [x] 池借还、首次/复用延迟符合预期
- [x] `store.ready` 2 秒内只回 bool
- [x] `StoreUnavailable` 文案不含 DSN
- [x] 关池幂等、可重建、退出无析构报错
- [x] 外部 PG 判定与 `pg_dump` 版本前提
- [x] 便携 PG 搬家检测 + 重取
- [x] `bash scripts/check.sh` 全绿（501 passed）

## 7. 已知坑

- **`pg_ctl start` 起的库会随 shell 结束被回收**（本机验证时需要「启动 + 测试」放同一次调用）。
- **池懒建连**：冷池的第一次 `ready()` 会花 ~1.7s（建连），不是 bug。
- **`close_pool()` 不传 timeout 会在进程退出时报 `PythonFinalizationError`**。
- **不要对借出的池连接调 `close()`**：那会真的关掉池里的连接。

## 8. 后续（S5b）

`inference` 模块、Granite R2 切换、embedding 走独立 worker（Python 3.13）、
本地 chat / decision 模型后端；届时 `store/embedding` 的 Bekko provider 退役。

> Granite R2 是**推荐默认**，不是写死：模型目录开放，用户可换。
