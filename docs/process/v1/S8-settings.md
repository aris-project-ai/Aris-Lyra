# S8 设置页完整

> 状态：已完成（2026-12-06；逐点验收记录见 todolist #40）
>
> 代码入口：`src/aris/webui/routes/config.py`、`src/aris/webui/templates/config.html`、`src/aris/serve/restart.py`（新）
> 事实查看：`aris config list|show`；服务清单 `aris services list`
> 上游契约：`docs/process/v1.0.0-plan.md` §3.3（配置项与设置）、§5.1 S8 行

## 1. 一句话

把 S2 留的设置页骨架接上 `config.items` 元数据，长成**唯一图形配置入口**；
配重启编排（serve）与单实例锁（infra）。

## 2. 分层术语（本批商议定，防再被 AstrBot 结构带偏）

两个 core 不是同一个词：

| 层 | Aris 定位 | AstrBot 对应 |
|---|---|---|
| `cli/` | 入口组装根（薄） | `main.py`（176 行薄入口） |
| `serve/` | **编排层**：组装 / 启动 / 收尾 / 重启 | `core/initial_loader` + `core/process_restart.py` |
| `core/` | **领域能力层**：llm / CMCB / agent loop / 内外通道 | `astrbot/core/` 项目基底（什么都装） |
| `infra/` | 纯工具（不 import 业务） | （无对应分层） |

重启 = 「收尾编排 + execv 换自己」，是 serve 的既有职责变体；infra 装不下（须碰业务收尾）；
core 不装编排。webui 经总线 `call("system.restart")` 触发，不 import serve。

## 3. 硬规则（§3.3 + 本批商议）

- 保存按钮 = **内容区左下角圆圈钮**（参考图 `tmp/webui-reference/settings.html` 的
  `.icon.bottom-action`）；仅存在未保存改动时出现；不做逐项即时保存。
- **三条防污染纪律**：
  1. 前端偏好（show_raw_keys / 各模块高级开关）只进 `<data>/state/ui.json`，绝不写进任何模块 toml；
  2. 设置页保存**白名单写入**：只写 `config.items` 登记过的键，未登记键丢弃 + 记审计；
  3. 「界面」偏好卡片从 ui.json 渲染，不注册进 config.items、不随配置档、不反向给 dataclass 加字段。
- 三个可见性标记不混用：`hidden`（任何 tab 不渲染）> `advanced`（模块级开关，默认不渲染）>
  `experimental`（原 tab + 实验室 tab 双呈现）。
- 生效：当前无模块提供 reload() → 全部呈现为「需重启」；机制留 `<module>.reload` 总线服务约定，
  有提供方的项才可标 hot（元数据 `apply` 字段已带出，本批只消费不生产）。
- 重启：优雅停机（停 MCP / 调度器、释放连接池、**PG 不停**）→ `os.execv` 原地替换同 PID；
  前端遮罩轮询健康，超时提示手动；「稍后重启」→ 侧栏底部持久提醒（`<data>/state/restart_pending.json`，
  启动时清除）。
- 单实例锁：`<data>/state/instance.lock` flock；不写 pid、不删锁文件、SIGKILL 自动释放；
  serve 启动持锁、第二进程退出 1；execv 时 fd 不设 CLOEXEC，锁原地延续。
- CLI 不提供 `config edit`。

## 4. 施工任务

### T1 设置页数据面

- 消费 `config.items`：category → section → 卡片（名称 + 简述 + 控件，S2 原语）；
  分类 tab 条横向滑动；搜索过滤；配置档切换（接 S4 `aris config profile` 同一机制）。
- 可见性：hidden 不渲染；experimental 双 tab；advanced 默认不渲染。

### T2 保存与校验

- 保存 = 白名单收集 + 类型强转（nullable / choices / min / max / required）+ tomlkit 写回（保留注释）
  + 备份 + 审计；condition / section_condition 显隐联动（通用机制已落地，条件格式
  `{key, equals}`，S10 记忆项启用）；离开页未保存提示。

### T3 重启编排（serve）

- `serve/restart.py`：`request_restart()` 优雅收尾 + `os.execv`（标记文件由保存路由写——webui 不得 import serve）；
  装配时 `provide("system.restart", ...)`；webui `POST /system/restart` + 健康轮询遮罩；
  侧栏底部持久提醒（启动时清标记）。

### T4 前端偏好

- `ui.py` 扩展：show_raw_keys、per-module advanced 开关；「界面」分类偏好卡片。

### T5 单实例锁（填缝车道）

- 提取 `infra/instance_lock.py`；serve 启动持锁（第二进程退出 1）；`chat/history.py` reindex 换用同 helper；
  execv fd 不设 CLOEXEC 验证。

### T6 验收

- 只用前端完成全部配置走查；advanced 开关放开后仍可保存；实验室 tab 只收 experimental 项；
  双进程互斥 / SIGKILL 释放真机验证；check.sh 全绿。

## 5. 不在本批

- 统一连接页 CRUD（随 S9 平台批）。
- 热生效（无 reload 提供方；机制留约定）。
- WebUI en 文案（v1.x）。
- 决策门控 / autorun（S11）。
### §4.20 日志与可观测

> 定方向：日志重点是**输出可读**，不是查询（查询与实时流由 `/logs` 页面承担，已存在）。

**语言（2026-11-01 定）**

- **日志消息直接写中文，不做 i18n**（与 AstrBot 一致：它的日志也只是中/英文字面量，只有 Dashboard UI 走 i18n）。
- 理由：单一语言利于 grep、避免切语言后历史日志混杂、195 处调用点不用全改 key；
  日志里保留**技术锚点**（错误码 / 路径 / 字段名），英文用户也能定位；真正的用户提示（CLI 帮助与错误）走 i18n。
- 若将来要英文日志，走「msg_key + 参数」方案（文件英文、WebUI 按语言渲染），属 v1.x。

**格式与输出**

- 格式：`[HH:mm:ss.SSS] [WARN][vX.Y.Z] [模块:行号] 消息`；短级别 `DBUG / INFO / WARN / ERRO`；
  版本标记只在 **≥ WARNING** 时带（便于用户报 bug 时对版本）。
- 三档可读性：默认 WARNING、`-v` INFO（阶段 / 回合摘要）、`-vv` DEBUG（请求摘要、重试原因、耗时）；
  运维类命令默认 INFO。
- 启动阶段化输出：一步一行（播种 → 迁移 → 自启 PG → embedding 预热 → WebUI 监听），带耗时与结果。
- 文件：沿用 `logs/YYYY-MM-DD/aris.log` + 10 MB 轮转 + 保留 30 天（可配）。

**实时流与查询**

- `/logs/stream` SSE 已存在；v1 只补：载荷加 `file` / `line` / `version`、内存环 200 → 500、
  前端按级别过滤、显示「模块:行号」。
- `/logs` 页面保留文件浏览 / 分页 / 下载。

**质量与排障**

- 噪音源压制：`httpx` / `httpcore` / `asyncio` / `aiosqlite` / `apscheduler` 等第三方 logger 压到 WARNING。
- 上下文 id：contextvar 注入 `session/turn/call/plugin` 短 id，行尾 `sid=…`，不要求每个调用点手写。
- 错误日志带**处置建议**：维护一张映射（401 → 查 `secrets.toml` 的哪个 key、连接拒绝 → `aris db start`、
  端口占用 → 改 `serve.toml`、embedding 模型缺失 → 用到时（建知识库 / 启用记忆 / 选本地 embedding）才下载），并做敏感信息脱敏。
- 插件日志：宿主转发时加 `[Plug:id]` 前缀；**每插件级别覆盖**随插件系统再做。
- 重复告警做「首次 + 计数」收敛。
- **对话正文可入日志，但受约束**（2026-11-18 改，取代 2026-11-01 的「正文永不入日志」）：
  正文写在 `[chat]` 频道、**默认开、可整体关闭**；写入前脱敏（`sk-…` / `Bearer …` / `api_key=…`），
  单条超长截断并标 `…[+N]`；图片 / 音频只写占位。**审计仍只记元数据、永不写内容**。
  导出（`aris logs export`）默认剔除 `[chat]` 行。细节见 `docs/process/v1/S5-local-inference.md` §12。
- 审计与日志分工：审计保留结构化调用流水（服务 / 耗时 / 成败），日志负责人读，两边不重复打印。
- **审计不持久化（2026-11-08 定）**：只保留内存 `deque`，明确是**调试用**，重启即丢、不加表、不落盘、
  不做清理策略；页面写清「只反映本进程」。WebUI 侧栏**默认隐藏**审计入口，
  `webui.toml` 的 `show_audit = true` 才显示（`webui.show_audit` 进配置元数据）。

**明确不做**：OpenTelemetry trace、有界控制台 sink、日志消息 i18n（v1）。

