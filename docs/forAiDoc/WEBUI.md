# Aris WebUI（Dashboard + WebChat）

> 状态：契约
> 代码入口：`src/aris/webui/`（`aris web`）
> 事实查看：`aris web`、`aris doctor`、`aris serve`、`aris modules list|status`、`aris config list|show`、`aris services list`、`aris info`
> 契约真相在 `docs/process/v1.0.0-plan.md` §4.1 + §3.3 + §4.27 + §4.4 + §4.26 + `docs/process/v1.0.0-plan.md`（CLI 拆分 `S1`）+
> 本文只收 WebUI 专属约束，**不重复 §4.1**；**不写 service/config 表/文件名清单**。

## 1. 定位与边界

- **拆成 Dashboard（运维后台）+ WebChat（对话界面）一外壳**；TUI 仍只作开发调试；**最终对话界面不是 TUI**。
- **本体内置前端只有 WebUI**（桌面 / 手机客户端属于外部客户端，不属本体）；**前端不承载业务逻辑**；**所有路由 `core.call`**；**CLI 属后端，CLI 能力 ≥ 前端**。
- **网页对话**：v1.0 做 WebChat；**群聊 v1.x**；**不做 SPA**；**`STT/TTS` / 全双工 v1.0 不做**。
- **`/history`**：§4.26 **运维只读**，不是「多对话切换」；**No sessions**。

## 2. 技术栈

- **当前实现**：FastAPI + uvicorn；Jinja2 SSR；**Alpine.js**（vendor 进 `static/alpine.js`）；**UnoCSS**（`presetWind3`，产物 `static/app.css`）；marked.js + **DOMPurify**；SSE；单 worker；**CPU 密集路由不写 `async def`**。
- **样式管线**：Node 工具链只在仓库根 `webui/`，Python/wheel 不带 `package.json`/node_modules；`scripts/build-web.sh` 一条命令（`@unocss/cli` 扫模板 → `static/app.css`，同时 vendor alpine）；**产物提交入库**，`uv sync` 完不装 Node 也能跑；**不做 Tailwind 兼容层**。
- **请求日志**：只由 `RequestLoggingMiddleware` 出一份（uvicorn access log 关闭）；2xx / 3xx 记 DEBUG、4xx 记 WARNING、5xx 记 ERROR，静态资源不记。管理后台请求量大，INFO 级全打会挤掉别的模块。
- **UI 约定**：颜色 token 全部落在 CSS 变量（`html.dark` 与 `html[data-accent]` 只换变量），模板里**不写 `dark:` 前缀**；组件语义由 `uno.config.js` 的 shortcuts 承载；需要子选择器/JS 状态的结构写在 `webui/src/styles.css`；**不拼动态类名**，Jinja 条件类名每个分支写完整字面量。
- **深浅色与主题色**：两套 token + `prefers-color-scheme`；**主题色预设 6 + 自定义**，默认蓝 `#2563eb/#3b82f6`；偏好存 **`<data>/state/ui.json`**（前端偏好，不进配置档）；服务端渲染 `data-theme` / `data-accent`，首绘前由内联脚本补 `html.dark` 防闪白。
- **抄 DeepSeek Harness = 只抄界面/交互/信息架构，不抄代码/组件/架构**（DSH 是 React SPA；只作参考；**不做大面板**）。

## 3. 布局

- 三段式响应式；**不引入 SPA**；桌面/平板展开 + 折叠图标轨 + 手机覆盖抽屉；品牌 `Aris Lyra` + **`Dashboard | Chat`**；
  底部外链；`«`；状态持久化。
- 切到 Chat：侧栏换**角色列表**（一行一角色；头像位 v1.x）；点角色切会话。
- WebChat 与 Dashboard 同一外壳；顶部 **No sessions**；**先拆壳后长肉**；**S12 渲染**；先 P1–P4 + 外壳。
- 效果图硬规则：先看 `docs/process/assets/webui-2026-11-01/` + `docs/process/assets/webui-2026-11-28/`；只定骨架不逐像素；
  **图里没画到的按已定契约不自行延伸**；**不需要再补图**；**不过度设计**。

## 4. WebChat（#50；§4.1）

- **叫 WebChat 不是 WebSetting**；**只会话级快捷项**（模型 / 思考档位 / 调试开关 / 停止 / 队列）；**写 TOML 全局配置回 Dashboard 设置页**；#49。
- **No sessions**，不回溯；`/history` 运维只读；**`chat.submit` 同一队列**，不另起。
- **非气泡**：自己右、Aris 左；整行；圆头像 + `Name` + 正文；**来源 `Character → Platform name`**；**`Do something`**（调了什么 + 几次；错误工具红标题 = 工具 + 错误）。
- **`thinking.efforts` off/low/high/max 角色级**；`off_supported=false` 隐藏。
- **输入区**：`+` 传**图片/文件**（v1 只图片）；**大片空白 = 输入框**；`Model` + 小字 `context percentage`（**只展示**）；点 `Model` 浮层 `provider/model` + `Thinking`；**Send 图标 / Stop 圆心正方形；点一下优雅、点两下强制；已执行工具不回滚；不做 `/#stop`**。
- **`/#` 三端分治**：`/#` 本体只放通用语法与通用控制动作（new-s / new / model）；TUI（调试手段）自管 `/#clear`、`/#quit`/`/#exit` 与终端帮助，消息平台自管平台帮助与入口，**WebChat 自管自己独有的 `/#` 功能与呈现，三端互不复用 TUI 帮助**；命令不进会话历史。
- **WebChat 展示完整流**（工具调用 / 思考 / 向某平台发送消息），因此豁免「消息平台回复必须经 `send_message`」的总提示：WebChat 直接呈现模型输出，不额外投递到平台。
- **QueueDock**：流式期间、不限、只本人、Delete + 立即停止当前输出并发送、**不是 steer**、**编辑 v1.x**、不做大面板/排序/拖拽/批量；**`queue_max_messages=200`**；`chat.queue.status`。
- **调试三开关**：思考链 / 工具调用 / 记忆命中；默认全关；存 `<data>/state/`；不进 `<data>/config/`。
- **空态/错误态/加载/SSE 断线重连已最后收敛，不等图，不过度设计**（见下 §5；参考 DSH + AstrBot + 已给草图；`S12` 渲染）。

## 5. 前端三态 + 报错文本（不要混）

### WebChat 空态 / 错误态 / 加载态 / SSE 最终收敛（根据 Aris 项目性质，不过度设计）

- **根据项目性质**：Aris 是**赛博生命 / 拟人**，**不是多会话 SPA/SaaS**；**WebChat No sessions + 单一当前会话 + 不回溯**；**并发输入串行 `chat.submit`**；
  **Matrix/TUI/WebChat 同队列**；**Jinja SSR + Alpine 不 SPA**；**`core.call`**；**CLI ≥ 前端**；**WebChat 不改全局设置**；**记忆独立 Dashboard**；
  **v1 不 STT/TTS/全双工、只图片**；**诚实/透明 + `Do something` + 调试开关**；**`S9/S12` 落，不改代码**。
- **空态**：**首屏无消息 `No sessions` + composer 保留 + 不假造历史 + 不假装有工具**；**不是错误、不发报错文案**；**`_state_empty` 数据区空另算**；
  **`Do something` 无工具不显示**；**QueueDock 无待发不显示**；**`/history`/memory `uninitialized`/`_state_empty` 分开**；**`session_stale` 重建不发报错文案**。
- **加载**：**`_state_loading` 区域级、不遮整页、不重挂 composer、最小高、`aria-live`**；**不等于 `thinking`/`Do something`/streaming**；
  **模型中 `thinking.efforts` + `Do something` + `QueueDock` + `Stop` + `chat.queue.status`**；**不 `alert()`**；**`queue_full` 不报错文案**；**没输出 `Stop` 不显示**。
- **错误**：**`_state_error` retry** + **`_state_empty` 分开**；**`Do something` 工具红标题、单工具失败不整轮失败、不触发报错文案**；
  **整轮失败 `llm_error_mode off/raw/auto/custom` + `custom`+`help` + `error_text`>`llm_error_text`**；**raw/auto/custom 与 `_state_error` 分开**；
  **`session_stale`/`queue_full`/SSE/记忆/工具 分开**；**服务端映射、不 `alert()`、不暴露 key/路径/traceback**；**`S9`**。
- **SSE**：**`text/event-stream` + `EventSource` + cookie + `onopen` + `onerror` + `tojson` + 文本节点 + 不 token query + 不 XSS + CPU 不 `async def`**；
  **`onopen` 恢复、断线分隔、不补历史、不 `Last-Event-ID` replay、不重发 `chat.submit`、不重跑工具、不重复已输出、不重新发报错文案**；
  **连接态单独，不混 `_state_*`/`llm_error_mode`/`queue_full`**；**`SSE 插分隔不补历史`**；**DSH 退避参考不抄架构，AstrBot retry 参考不抄观感**；**历史 `/history` 另走 `core.call`**。
- **不加额外态/不做大面板/不做 SPA/不做重试注入/不做 `steer`/不做编辑待发 v1/不做 `/#stop`**。

### 5.1 前端三态（加载 / 空 / 错；§4.27⑧）

- 每个数据区域三态齐全；**加载**区域内一行不遮整页；**空**一句话 + 下一步；**错**可重试 + 错误文案**服务端集中映射，前端只显示**；表单 inline；**3 s toast**；**不 `alert()`**。
- 收成 Jinja include：`_state_loading.html` / `_state_empty.html` / `_state_error.html`。
- **不是「报错文案」**。**`session_stale`** 重建等不发报错文案。**CMCB 三态**是服务缺失，另一回事。

### 5.2 报错文案（四态；§4.27⑬；`llm_error_mode`）

- **本轮无法完成**向来源发一句；与前端三态/单工具失败分开。
- **`off`** 不出现；**`raw`** **直接把原始报错发过去**（不映射不改写；**不等于 `auto`；`S9` 评估/抹掉 key/path/traceback/response body，不绕过安全**）；**`auto`** **映射摘要**（学 AstrBot `llm_error_messages`：`noProvider`/`providerNotFound`/`invalidProviderType`/`invalidSessionProviderType`/`requestFailed`/`blockedProvider` + 模板 + `LLM_ERROR_*` + 超时/鉴权/网络不可达/配额/未知；**不带 key/路径/traceback**；角色优先 + 内置文案；v1 zh-CN）；**`custom`** **我们自己配置的文字**。
- **默认 `custom` + `llm_error_text="help"`**；**角色 `character.toml error_text`（不同角色语气，所以要角色级 custom）> 全局 `settings.llm_error_text`**；空/缺用全局；**`llm_error_message` 退役**；**文案常量不硬编码**；**`custom` 还是我们自己的，`auto` 才 AstrBot**。
- **触发**：A 入口/配置 + B 执行失败；**C 不在范围**（单工具失败/后台维护/启动/门控/掉线/`queue_full`/记忆写失败/两周记失败/`session_stale`重建）；一轮最多一条；DB 不可用房间 5 分钟冷却；**`S9`**；**单工具失败不触发**。
- **代码现状**：仍单一 `settings.llm_error_message` + `StreamDelta`，**四态 + `llm_error_text` + `error_text` 未实现**，`S9` 落；**本轮不改代码**。

### 5.3 SSE

- `text/event-stream`；**cookie 鉴权**，不用 token query；浏览器自带重连 + **`onopen` 恢复文案** + **断线分隔线**；**SSE 插分隔不补历史**；`tojson` + 文本节点；无订阅者静默丢；**CPU 不 `async def`**。
- **DSH 参考**：`ConnectionRecoveryConfig` 退避（`backoffBaseMs=500/factor=2/max=10000`、`generationReadyWarnMs=3000/timeout=15000`）；**不抄架构**。
- **AstrBot 参考**：`ChatLoadError` + `retry` + no-data + loading；**不抄观感**。

## 6. 鉴权 / 配置 / 安全

- **鉴权**：密码、一次登录 7 天；**HMAC 签名 `aris_session`**；**HttpOnly + SameSite=Lax，不设 Secure（无 HTTPS）**；登录限流 5/5min 不暴露剩余不封 IP不验证码；**免鉴权模式**：未配密码放行但**强制回环** + warning + 显式分支不松匹配；`/login` 302；`/logout`；**鉴权不前缀宽匹配，精确集合 + 前缀分离**。
- **监听**：默认 `0.0.0.0`+`::`；**不暴露公网，仅局域网/VPN；鉴权密码必设**（免鉴权强制回环）。
- **配置**：`<data>/config/webui.toml`；**CLI > toml > 代码默认**；`aris web --host/--port`；**不 `.env`**；**密钥 `<data>/config/secrets.toml`(0600)**，key 名即 env；**不把 key 展示**。
- **密码一律存 hash，不落明文**：`[webui] password_hash`，格式 `scrypt$n$r$p$<b64 salt>$<b64 hash>`；
  标准库 `hashlib.scrypt`（`n=2^15` / `r=8` / `p=1` / `maxmem=64MB`，约 0.12s）。
  旧配置的明文 `[webui] password` 仍可登录，但启动时 warning 提示迁移（**未来版本移除**）。
- **改密码**：CLI `aris web password set|clear`；WebUI 设置页「修改密码」写入后**强制登出**。
  两者都只写 `secrets.toml`（0600），不经环境变量。
- **XSS**：marked.js 输出过 **DOMPurify**；SSE `tojson` + 文本节点；Jinja `job["items"]` 不 `.items`；**文案不硬编码 + i18n `t()` zh-CN**；`<data>`。
- **`STT/TTS` / 全双工 / 插件 / 更细鉴权 v1.0 不做**；v1.1 插件。

## 7. CLI 拆分 + 共享底层 + `<data>`

- **CLI 拆分** `aris/cli/` 独立顶层包、不放 `core/`、不做可开关 CMCB 模块；`parser/main/commands/*`；`--version`(唯一源 `__version__`)+`--help`；`aris.cli:main`；**`aris web` → `cli/commands/*`**。
- **「CLI 拆分」vs「不为复用改 CLI→共享底层」分开**：拆包 + **共享底层函数**（`load_providers`/`fetch.*`/`audit.*`/`core.call`），**不为 WebUI 改 CLI**。
- **`<data>`**，不写 `data/`；运行时数据不进 git；`assets/`（项目根图标/横幅）不是 `<data>`；`tmp/` 项目根参考不进 `<data>`。

## 8. 当前实现 vs 待做

- **已实现**：Jinja SSR 外壳（三段式 / 折叠轨 / 手机抽屉）；`Dashboard | Chat` 分段；侧栏导航分组；主题与强调色（`ui.json`）；`_state_*.html` 三态；providers / skills / config / logs / audit / knowledge / history / memory / characters / backup / password / about 页面；SSE（日志、审计）；密码鉴权；`core.call` 全部走总线；**`S5.5` 已把样式层换成 UnoCSS**。
- **骨架页（未接数据）**：`/local-models`（待接 `inference.page.overview`）、`/mcp`（待接 `mcp.tools` 总线服务）；只渲染空列表 + 空态，不编造假数据。
- **待做**：WebChat 全部（S12）；角色侧栏数据（S12）。
- **不建 `/models` 页**：提供商页已含「允许模型列表 / 联网模型列表」，同一份事实不设两处；**`S5.5` 已删该死链**。
