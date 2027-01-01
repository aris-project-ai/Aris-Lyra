# serve 模块 —— 启动编排（`aris serve`）

> 状态：契约
> 代码入口：`src/aris/serve/`
> 事实查看：`aris serve --dry-run`、`aris services list`、`aris doctor`

## 1. 定位与边界（定案）

serve 是**组装根 + 启动编排**，相当于一次 `init`：把各模块按顺序拉起来，前台打印
日志与启动清单，`Ctrl-C` 收尾。它自己不做业务，只调用别人的启动动作。

明确边界：

- **单向**：serve 只**调用**别人的启动动作，**不对外提供查询/获取接口**——不注册
  `serve.status` 之类服务给别人读。谁要状态谁去问模块自己
  （`store.health` / `knowledge.status` / `platforms.status` / `llm.providers.load` …）。
- **非守护**：不做 daemonize / systemd / 后台化。前台运行，终端就是日志窗口；
  将来若真需要守护，由外部工具（systemd user unit / tmux）包裹，不写进代码。
- **不含 TUI 对话**：`aris tui` 独立（调试手段，且会和常驻服务抢终端）。
- **不做服务发现**：跨模块能力由 `service/` 契约声明与 `.bind()` 绑定，不经字符串查表。

## 2. 「服务」分三类：不是所有模块都需要 start

| 类 | 模块 | 需要启动动作吗 |
|---|---|---|
| ① import + `register()` 即就绪 | `core.llm`、`character`、`behavior`（工具 / skills）、`http.request` | **不需要**启动步骤——组装根 import 后调用 `register()`（可关模块）；`core` 服务由 `assemble()` 显式注册 |
| ② 需要外部资源 / 耗时 | `store`（PG 起没起、embedding 预热）、`knowledge`（迁移、索引、计数） | **需要**真实步骤 |
| ③ 入口 | `webui`（HTTP server）；将来 `voice`、平台适配 | 由 serve 决定是否拉起 |

所以 serve 不搞「每个模块都必须实现生命周期接口」的形式主义：①类模块不写任何 hook，
②③类模块各自绑定对应的启动 / 收尾契约，serve 侧只持一张**有序清单**逐个调用契约。

## 3. 启动顺序

固定有序清单（顺序可读优先于自动拓扑排序，够用且好调）：

| # | 步骤 | 动作 | 档位 |
|---|---|---|---|
| 0 | `services` | 核验各模块声明的依赖服务都已注册（缺一即 ERROR） | **fatal** |
| 1 | `data` | 幂等创建 `<data>/` 下必须带的目录（`characters/` / `skills/` / `autorun/`）；可迁移性 D14 | optional |
| 2 | `instance` | 对 `<data>/state/instance.lock` 取非阻塞排他文件锁；被占用或无法建立锁都立即退出（见 §4） | **fatal** |
| 3 | `core.llm` | import 触发注册；校验 `providers.toml` + 体检（缺 key / 无可用模型等） | optional |
| 4 | `character` / `behavior` | character：解析 / 播种默认角色（`character.resolve`）并报角色数与默认 `cid`；behavior：装配进程级运行时（工具 + skills 菜单） | optional |
| 5 | `store.db` | 探活；没跑则**自启**便携 PG（端口被占则换端口、二进制跑不起来则重获取、角色名在线对齐）；跑迁移到最新 | **required** |
| 6 | `store.embed` | **后台预热** embedding（就绪标志；见 §4） | optional |
| 7 | `knowledge` | 建表 / 建索引 / 统计文档与块数 | optional（依赖 5） |
| 8 | `memory` | 打开角色绑定的记忆库（full / lite；按 `startup_mode` 可标「待用」，见 §4） | optional（依赖 5） |
| 9 | `inference` | 运行时与模型盘点（向量计算在 worker；按 `startup_mode` 可标「待用」） | optional |
| 10 | `autorun` | 启动调度器并按 PG 单表重建触发器（`autorun.start`；漏跑补偿在此发生） | optional（依赖 5） |
| 11 | `platforms` | 启动消息平台账号（`platforms.start`，后台常驻；连不上不影响整机，账号级隔离） | optional |
| 12 | `webui` | 端口探测 → 起 HTTP（见 §4）；**resident** | optional |

说明：探针是「只读 + 可失败」的体检（`aris doctor` 复用同一份），启动动作才是真正
拉东西；`--dry-run` 只跑前者。`store.db` / `store.embed` / `memory` 按 `startup_mode`
与消费者判据可标为「待用」（清单符号 `·`），此时不执行探针与启动动作（见 §4）。
`needs` **只负责启动顺序与 `--only` 闭包**，不再「依赖失败就跳过依赖方」——
每个模块自己降级、残缺运行（见 §5）。

终端输出形态（清单结构化，便于日志检索）：

```
aris serve v1.0.0  data=…/data  pid=12345
✓ services     各模块声明的 24 个依赖服务全部就绪
✓ data         …/data：必须带的目录齐备
✓ core.llm     3 提供方，默认 deepseek-v4-flash-free
✓ character    1 个角色（Aris）；默认 cid 9f3a2c…
✓ behavior     3 工具 / 4 skills（运行时已装配）
✓ store.db     PG @127.0.0.1:55432（本次自启，角色 aris）；应用迁移 0 条
✓ store.embed  384 维；后台预热中（granite-embedding-97m-multilingual-r2，推荐默认、不锁死单一模型）
✓ knowledge    1 文档 / 129 块，索引已就绪
✓ memory       1 个库，1 个角色已绑定
✓ inference    运行时 4 个；模型 8 个；CPU 24 核 / 8 线程
✓ autorun      已重建 3 个触发器
✓ platforms    2 个账号已启动（Matrix），连接在后台进行
✓ webui        http://127.0.0.1:9690（免鉴权模式：仅本机）
各模块声明的 24 个依赖服务全部就绪 · Ctrl-C 停止
```

> 末行由 `serve/steps.py` 按 `webui.REQUIRED_SERVICES` 的**实际条数**生成（每加一条依赖
> 就会变），故上方数字只是某次运行的快照；契约绑定清单以 `aris services list` 为准。

预热完成后再补一行：`✓ store.embed  就绪（用时 21s）`。

## 4. 重资源启动策略（定案）

### 三档启动策略

便携 PG、本地模型运行时（embedding worker）与记忆按 `<data>/config/serve.toml` 的
`startup_mode` 决定启动时机；`modules.toml` 仍只管模块启用与否，两者职责不重复。

| 档 | 语义 |
|---|---|
| `always` | 每次 `serve` 都拉起三类重资源（PG 缺则自建、worker 预热、打开角色绑定的记忆库） |
| `on_demand`（默认） | 模块启用且存在可计算的实际消费者才在启动期拉起，否则对应步骤标「待用」 |
| `lazy` | 启动期一律「待用」，首次真正使用时由单飞锁后台拉起，不阻塞消息热路径 |

消费者判据只用**不依赖 PG 的本地事实**：`platforms.toml` 有未禁用账号（去重表在 PG）、
`<data>/knowledge/` 有受支持源文件、角色 `character.toml` 绑定的 `library_id` 不是 lite 文件
（即 full 记忆库）。`pgdata/` 存在不算消费者；知识库是条件消费者（有文档才触发 PG 与
embedding）；WebUI 不算 PG 消费者（离了 PG 可降级运行）；对话历史不预先算消费者
（首条消息走 lazy 排队等待）。`--skip store.db` 或 `store` 模块关闭属显式禁用，
不是「待用」，`chat.submit` 立即返回 `store_unavailable`。

**lazy 首次使用**：`store.startup_state` / `store.ensure_started` 暴露状态与单飞触发；
`chat.submit` 遇「待用 / 启动中」关住 `InboundPipeline` 的执行闸门、入队等待，
后台启动完成后自动放行；启动失败按 `format_llm_error` 四态把角色级报错文案发回来源。
`store.ready` / `store.connect` / `store.likely_running` 在待用期快速短路，不白等连接池超时。
`store.embed` 首次取向量触发单飞预热。

**来源与获取**：系统 PostgreSQL 优先（`ARIS_PG_BIN > 系统 pg_config > <data>/pg`，`<data>/config/store.toml` 提供 `pg.source`）；系统 PG 主版本与清单钉不符、缺对应版本 pgvector、`pgdata/PG_VERSION` 与系统主版本不符、或没有系统 PG 时，一律不自动下载便携 PG、不切数据目录、不删 `pgdata`，WebUI 提示安装 / 升级系统版或点「安装便携版」按钮（后台只写 `<data>/pg`）。连接外部已运行的 PG 服务（`ARIS_PG_DSN`）为实验性。

**收尾**：`stop_db_on_exit` 只停「本进程拉起的」实例（含按需与 lazy 拉起的），
原本就在跑的不动；不注册系统服务、不后台常驻。若本次没有任何常驻步骤（webui 未启用
或被 `--skip`），serve 启动完就退出且不执行收尾停止。

#### 换机与启动幂等

换机 = 新机 `git clone` → 拷 `<data>/` → `uv run aris serve`。四个缺口依次在这条路径上处理
（实现全在 `store/pgenv.py` + `store/bootstrap.py`，不落任何"已验证状态"进库）：

| # | 缺口 | 处理 | 失败时 |
|---|---|---|---|
| ① | 便携 PG 二进制**平台相关**（Linux x86_64 ≠ macOS ≠ aarch64） | `probe_runnable()` 真的执行一次 `postgres --version`（不是查 `.exists()`）；跑不起来且来源是 `<data>/pg` → `bootstrap_env(force=True)` 删掉这个**可重建**目录重新获取 | 系统装的 PG 跑不起来 → 报错并给可操作提示 |
| ② | `pgdata` 属主绑定旧用户名 | `ownership_error()` 比对属主与当前 euid，**不自动 chown**，把命令写清楚 | 报可操作错误（`sudo chown -R …` 或删 `pgdata` 重建） |
| ② | 集群**角色名**是 initdb 时写下的（旧主机用户名） | 新建集群统一 `initdb -U aris`（与主机无关）；老集群用 `align_user()` 实连候选角色：本机用户名 / `aris` / 从 `pg_authid` **离线扫出**的角色名 / `pgdata` 属主 / `postgres`，命中即写 `pgdata/aris-role`（随数据一起搬走） | 全不通 → 提示用 `ARIS_PG_USER` 指定 |
| ③ | 固定端口可能被占 | `choose_port()` 启动前探测，被占则向内核要一个空闲端口；端口**不写任何配置**，运行中实例的端口留在 socket 文件名（`.s.PGSQL.<port>`）里，`aris db status/psql` 等独立进程据此反推 | —— |

另外两处启动幂等：`<data>/` 分层由步骤 `data` 负责（`paths.ensure_dirs()`），
崩溃残留的 `postmaster.pid` 与 `.s.PGSQL.*`（含 `.lock`）由 `_clear_stale_runtime()`
在启动前清掉（只清第一次也是唯一一次：`is_running()` 已确认服务不在）。

### embedding：后台预热（后台 + 就绪标志）

- 形态：**后台线程预热，不阻塞清单打印**；就绪标志对外可查，检索侧若早于就绪
  **等待**而不是失败；就绪时日志补一行耗时。
- 时机由 `startup_mode` 决定：`always` 直启，`on_demand` 有知识库或 full 记忆库消费者才预热，
  `lazy` 在首次取向量时触发单飞预热。首次下载模型 2–3 分钟进度尽力而为给阶段，不假造精确百分比。

### 单实例：内核文件锁

- **仲裁范围是 `<data>`，不是整台机器**：不同 `ARIS_DATA_DIR` 的实例互不影响；同一 `<data>`
  只有一个主写者，避免 Matrix `/sync` 互踩、会话双写与维护任务重复执行。
- `aris serve` / `aris web` 在 `data` 步骤之后、其余模块启动之前，对
  **`<data>/state/instance.lock`** 打开 fd 并取 **非阻塞排他 `flock`**，fd 由进程持有到结束。
  实现归 `infra/`（Linux / macOS 用 `fcntl.flock`；Windows 随对应打包批次用 `msvcrt` 等价实现），
  **不经过 store、不依赖 PG 可用**。不再需要 `store.claim_primary`。
- 文件**不写 pid、不看内容、正常退出也不删除**。锁状态在内核，正常退出、异常崩溃、`SIGKILL`
  都自动释放；留下的空文件下次直接复用，无手工清理。清理 `state/` 时也不能删正在使用的锁文件。
- 被另一个实例持有：打印「另一个实例正在使用该数据目录」，**退出 1**。锁文件无法创建 / 打开 /
  加锁（不是「被占用」的其他 I/O 错误）同样退出 1——安全网不能降级成 warning。
- **`os.execv` 原地重启必须交接锁 fd**：重启前只把该 fd 设为可继承并传给新进程，新进程沿用同一个
  open file description 后立即恢复为不可继承；不在 exec 窗口释放重抢，也不让普通子进程继承。
- `aris knowledge add` 这类短命令**不参与**（只写自己的表，不与 chat 抢会话写入）；
  `--dry-run` / `aris doctor` 只探测，**不取锁**。
- 仲裁只承诺本机、本地文件系统；NFS / SMB 的锁语义未验证，不承诺跨主机互斥。
- v1 **不做** rescue 模式（第二实例只起 WebUI）；真有需求再议。

### webui：默认并入，端口被占则向上 fallback

- `aris serve` 默认拉起 WebUI；`aris web` **保留**（单起管理后台）。
- 从 `webui.toml` 的端口起向上扫 **10** 个（代码常量），第一个能 bind 的即用；
  被别的程序占用 → 顺延并在日志写明（如「9690 被占用，改用 9691」），**不再拒绝启动**。
- 成功 bind 后写 `<data>/state/webui.json`（原子写）：`{addr, pid, started_at, app_version}`；
  正常退出删除，崩溃残留由读者按 pid 存活 + `/api/health` 判失效。**单实例下只有一份**，
  不需要每 pid 一份，也没有 primary / rescue 的选择。
- `aris web` 走同一道探测。
- 免鉴权模式（未配 WebUI 密码 → 只绑回环）沿用既有护栏。

## 5. 失败分级、状态与退出（定案）

### 档位（只决定「能不能继续」）

| 档位 | 步骤 | 失败时 |
|---|---|---|
| `fatal` | `assemble()` import 失败、`services` 自检失败、`instance` 锁被占用或无法建立 | **立即中止、退出 1**，不进入后续步骤 |
| `required` | `store.db` | 记 error、标 `failed`，**继续启动其余步骤**；结束时**退出 1** |
| `optional` | 其余 | 只影响自己，结束时**退出 0**（只有它一个失败时） |

- **`needs` 只负责顺序与 `--only` 闭包**，不再「依赖失败就跳过依赖方」：每个模块自己降级、残缺运行。
- **模块关闭 ≠ 资源不可用**：`modules.toml` 关掉的模块不装配，依赖它的模块**级联关闭**（标 `skipped`）；
  模块已装配但外部资源不可用（PG 没起、Matrix 连不上）→ 模块自己降级，**不级联**。
- 步骤状态四态：`ok` / `degraded`（起来了但不完整）/ `failed`（没起来）/ `skipped`（未装配或被
  `--only` / `--skip` 排除）。`degraded` 只作状态，不单独决定退出码。
- **每一处降级、跳过、失败都要有日志**（error / warning），并附**可执行的下一步**
  （如「数据库未运行：在项目目录执行 `aris db start`」）。**严禁静默降级**。

### 常驻与退出条件

- `ServeStep` 增加 `resident` 与 `stop`：`webui` 阻塞主线程（`uvicorn.run`），`platforms` 是后台常驻。
- **有 resident 才保持前台**；没有 resident（`--only store.db`、全被 `--skip`）→ 启动完成即退出。
- 常驻步骤**全部起不来** → 退出 1；至少一个起来 → 进程继续，最终按本次失败汇总给退出码。
- 启动步骤不设统一超时：每个 start 自己保证有界与回滚；运行期**不做动态补齐**。

### 数据库不可用（明确的降级面）

- `store.db` 失败不阻止 `webui` / `platforms` / `chat` / `knowledge` / `memory` 启动，它们各自记为 `degraded`。
- 新增 `store.ready`：`connection(timeout=2)` + `SELECT 1`、**不抛异常**，只返回 bool；
  `chat.submit` 用它判断，不用会跑子进程的 `store.db_status`。
- `chat.submit` 的 `reason` 增加 `store_unavailable` / `llm_unavailable`（入口拒绝，不排队）。
- 平台入站仍收，按 §4.4 的 报错文案 提示（每房间 5 分钟冷却，故障第一条立即发）。
- `aris tui`（TUI / `--once`）DB 不可用 → 内存模式继续 + warning；平台入站则拒绝并提示。

### 退出码

| 退出码 | 含义 |
|---|---|
| `0` | 成功；一次 Ctrl-C / SIGTERM 优雅收尾；或本来就没有常驻步骤 |
| `1` | `fatal`；`required` 失败；唯一的常驻步骤起不来 |
| `2` | 用法错误（CLI / argparse） |
| `130` | 启动未完成时被 Ctrl-C；或收尾期间**再次 Ctrl-C** |

- systemd 视 SIGINT / SIGTERM 为 clean：**捕获后优雅收尾返回 0**，不要返回 130。
- 不加其他细分码，脚本化靠 stdout / stderr 区分。

### 收尾顺序与中断

- 固定顺序：`platforms.stop`（≤10 s，停入站、flush 出站）→ `chat.drain`（≤15 s，等当前轮）
  → WebUI 自停（uvicorn）→ `store.stop`（只停自己拉起的实例）。
- 每个 `stop` 必须**幂等**；单个 stop 失败只记 warning，继续下一个。
- 启动期第一次 Ctrl-C 也走同一收尾：`run_plan` 放进 `try/finally`，不是只在运行态才接信号。
- 收尾期间第二次 Ctrl-C → 立即退出 **130**，日志提示「数据库可能仍在运行，用 `aris db stop` 停」。
- 排队但未开始的消息在 `chat.drain` 超时后丢弃，记 warning；平台 `event_id` 已记为已处理，
  不重放（v1 不做持久化待处理队列）。

## 6. 调试选项与配置（定案）

CLI（默认全启）：

| 选项 | 作用 |
|---|---|
| `--only store,knowledge` | 白名单：只启动列出的步骤 |
| `--skip webui` | 黑名单：从集合里去掉 |
| `--dry-run` | 只做探针与清单打印，不实际启动任何东西 |

优先级：`--only` 先定集合 → `--skip` 再减 → **CLI 覆盖配置**。
不再加 `--no-db` / `--no-web` 之类的糖（等价于 `--skip db,webui`，KISS）。

`<data>/config/serve.toml`（模块级，加载方式同 `store/conf.py`）：

```toml
startup_mode = "on_demand" # always / on_demand / lazy（PG / 本地模型运行时 / 记忆的启动策略）
stop_db_on_exit = true     # 退出时停掉「自己拉起的」那个
web_enabled = true         # 是否并入 WebUI
skip = []                  # 默认跳过的步骤（CLI --skip 追加）
```

WebUI 自身的 `host` / `port` / `session_days` 仍归 `<data>/config/webui.toml`；
serve 只管「启不启」。

## 7. 与既有入口 / 模块的关系（定案）

- **唯一组装根（已落地）**：`serve.assemble()` 是唯一一份「import 哪些所有者模块」
  的清单；服务自检由 `services` 步骤统一做。**v0.4.4 W3 起该清单来自
  `<data>/config/modules.toml`（`src/aris/infra/modules.py`）**：关闭的模块不 import、
  也不调用 `register()`，依赖被关的模块级联关闭（记 error、步骤标 skipped、不退出）；
  可关模块的 `__init__` 不 `.bind()`，`assemble()` 在 import 后调用 `register()`（见 MMCB.md）；
  `aris modules enable|disable`
  只写文件、下一次启动生效。`aris serve` / `aris web` 都走它，
  测试在 `tests/conftest.py` 里调它，`webui.create_app()` 只搭 HTTP 层、不再自己
  import 各模块；`cli.py` 与 `webui/__init__.py` 不重复维护。
  依赖清单仍由各模块自己声明（如 `webui.REQUIRED_SERVICES`），避免「谁需要什么」
  的知识搬到 serve 里重新写一遍。
- `aris web` → 先 `serve.assemble()`，再跑 `webui` 那一步（端口探测也在其中）；它和 `aris serve`
  一样必须持有 `instance.lock`（WebUI 也能改配置、摄入知识库，不是只读进程）。
- `aris tui` → **调试入口，不自启服务**：不触发 PG 自启、不触发 embedding 预热，只 import 自己需要的模块
  （保持轻量组装）。它同样尝试 `instance.lock`：拿到 → 正常写 PG / JSONL；拿不到（serve / web / 另一个
  TUI 在跑）或 DB 不可用 → **内存模式**继续并记 warning。理由：TUI 是随手敲的调试入口，不该为它等 20s
  或改动系统状态。
- `aris doctor` → 环境自检（Python / C 扩展 / .env / 数据目录）+ `serve.probe_all()`，
  与 `aris serve --dry-run` 走同一条探针路径，保证体检结论与启动结论一致。
- **WebUI 仪表盘「系统状态区域」**（v0.3.0 遗留待办）→ WebUI 直接调各模块自己的
  服务取状态，**不经过 serve**（对应 §1 的单向边界）。

## 8. 与后续计划的接缝（现在不做）

- `#3 对外接口` / `#4 多人格并行` / `#7 自动任务`：将来都跑在 serve 里，serve 会是
  长驻宿主。**现在只做启动编排**，不加会话管理、不加调度器（YAGNI）。
- `#5 上下文压缩` / 记忆系统：与本模块无直接耦合。

## 9. `S1` 已定 + `v1.x`

- **模型首次下载进度（2–3 分钟）**：**尽力而为做最简单百分比** + 阶段文字；**总量未知不假造百分比**；**不承诺精确**；**`S5` + `S13` + `SERVE` 对齐**；**不做复杂下载 UI**。v1.0 **已定**。
- **`--only` / `--skip` 也覆盖步骤内子动作**：不是只能跳整个模块；**`--only store.db` 只 `store.db`，不自动跑 `store.migrate`**；
  **`--only store.db,store.migrate` 都跑；`--only store.db --skip store.migrate` 只自启 PG 不跑迁移**；**`--skip webui,store.embed`**；**`--skip store.migrate`** 只跳这一步；**可组合 `--only/--skip` + `--dry-run`**；`S1` + `SERVE`。v1.0 **已定**。
- **`[v1.x]` 第二实例「只起 WebUI」rescue 模式**：**v1.0 第二实例直接退出 1**；`instance.lock` `flock` 单写者不被抢；
  **v1.x `rescue mode`：第二实例只起 WebUI，不启动 `serve`/`store`/`inference`/`mcp`/`autorun`/`platforms`，不迁移，不启动 PG/embedding，不写 `<data>`，不释放/抢 `instance.lock`，不杀第一实例**；
  **读第一实例 `webui.json`/`<data>` read-only；WebUI rescue 给查看/诊断/恢复入口，不写 `chat.submit` 与任何契约服务**；具体入口 `--rescue` v1.x 再定；**v1.0 不实现**。
