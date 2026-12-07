# S2 WebUI 外壳与样式管线

> 状态：已完成（2026-12-02；`v1.0.0` 大体完成、`S14` 前再移入 `docs/archive/`）
> 契约：`docs/process/v1.0.0-plan.md` §4.1 + `docs/forAiDoc/WEBUI.md` §2/§3；TD 与设计图在 `docs/process/assets/webui-2026-11-01/`、`webui-2026-11-28/`
> 代码入口：`webui/`（前端源码）、`src/aris/webui/`（Jinja + 路由）、`scripts/build-web.sh`
> 事实查看：`aris web`、`bash scripts/build-web.sh`

## 1. 一句话

把旧 htmx + UnoCSS runtime 的后台换成 **Jinja SSR + UnoCSS + Alpine** 的同一外壳（样式层在 `S5.5` 一次性换成 UnoCSS，见 `S5.5-webui-unocss.md`）：
Dashboard / WebChat 两个视图、三段式侧栏（全宽 / 图标轨 / 手机抽屉）、深浅色 + 强调色切换，
**产物提交入库**，不装 Node 也能跑。这一批只做壳 + 管线 + 原语，不做设置页全量（S8）、不做消息渲染（S11）。

## 2. 已定决策（2026-11-30）

| 决策 | 结论 |
|---|---|
| Alpine.js 何时引入 | **S2 就打包进产物**（vendored `static/alpine.js`），只用于导航折叠与抽屉 |
| 旧页面处理 | **全部保留、路由不变**，只换外壳与样式（工具类映射到 CSS 变量 token）；内容重写在 S6–S11 |
| 深浅色 | **做切换入口**（跟随系统 / 浅色 / 深色），偏好存 `<data>/state/ui.json` |
| CI 产物校验 | **S13 CD 时加**；S2 只提供 `scripts/build-web.sh`，此约定记在本文件防忘 |
| 前端源码位置 | 仓库根 `webui/`（Node 工具链只在这里，Python 包与 wheel 不带） |

## 3. 目录结构

```text
webui/                          # 新增：仓库根，仅前端源码
├── package.json                # unocss / @unocss/cli / alpinejs
├── pnpm-lock.yaml
├── node_modules/               # gitignore
├── uno.config.js               # token 映射 / shortcuts / rules
└── src/styles.css               # CSS 变量 + 结构类（外壳 / 开关 / 正文排版）

src/aris/webui/
├── static/
│   ├── app.css                 # 构建产物（入库）
│   ├── alpine.js               # vendored 产物（入库）
│   ├── marked.min.js           # 保留
│   └── purify.min.js           # 保留
├── templates/
│   ├── base.html               # 三段式外壳 + Dashboard|Chat + 折叠/抽屉
│   ├── login.html + login_base.html
│   ├── chat.html              # WebChat 空壳（S11 填渲染）
│   ├── about.html
│   ├── _shell/_nav.html        # 侧栏（品牌 / 分段 / 导航 / 底部）
│   ├── _shell/_chat_sidebar.html
│   ├── _shell/_theme.html      # 主题 + 强调色面板（POST /ui/theme）
│   ├── _state_{loading,empty,error}.html
│   └── _primitives/_card.html / _field.html / _savebar.html
├── theme.py                    # 主题偏好读 / 写（ui.json）
└── routes/ui.py                # POST /ui/theme

scripts/build-web.sh            # pnpm install（必要时）+ unocss + vendor alpine
```

## 4. 任务与验收

- [x] 前端工具链：`webui/package.json` + `app.css` + `scripts/build-web.sh`（产物 app.css / alpine.js 入库）
- [x] 三段式外壳：桌面全宽、折叠图标轨、手机抽屉；`Dashboard | Chat` 分段；底部外链 + 折叠按钮
- [x] 主题：`html.dark` 与 `html[data-accent]` 只换 CSS 变量，6 预设强调色 + 自定义色；`POST /ui/theme` 写 `ui.json`
- [x] 三态原语 `_state_loading/_state_empty/_state_error` + 设置页原语 `_card/_field/_savebar`
- [x] `/chat` 空壳（No sessions + 空态 + 输入区壳）与 `/about`
- [x] 旧页面保留、工具类映射到 token；旧 htmx、`uno.js` 均已删除
- [x] `tests/test_webui_shell.py`（产物入库 / 外壳 / 主题 / 防动态类名）

验收：

| # | 判据 |
|---|---|
| 1 | `bash scripts/build-web.sh` 能重建 `static/app.css` 与 `static/alpine.js` |
| 2 | 不装 Node 也能 `aris web`（产物已入库） |
| 3 | 三种形态对 `webui-2026-11-01` 结构图（全宽 / 图标轨 / 手机抽屉） |
| 4 | `Dashboard | Chat` 可切，Chat 空壳无报错 |
| 5 | 主题切换写 `<data>/state/ui.json` 并在刷新后生效 |
| 6 | `bash scripts/check.sh` 全绿 |

## 5. 已知坑

- **UnoCSS 只扫命令行给的 patterns**：`content.filesystem` 只服务编辑器提示，**模板 glob 必须显式传给 CLI**，否则产物只剩手写类且构建照样 exit 0。
- **shortcut 名不能以变体前缀开头**（`hover-` / `focus-` / `link-` / `dark-` / `disabled-` 等）：顶层会被拆成「变体 + 剩余类名」，静默生成不出任何东西。守卫在 `tests/test_webui_shell.py`。
- **`--no-preflights`**：UnoCSS 的 preflight 与 `styles.css` 里的手写 reset 冲突，本项目只用自己的 reset。
- **不拼动态类名**：`text-{{ x }}` 扫不到；整词选择 `{{ 'text-success' if cond }}` 可以（候选是字面量）。
- **`x-cloak`**：Alpine 接管前要隐藏，避免抽屉闪一下。
- **固定色不要写死**：深浅色只换 CSS 变量，模板里写 `text-gray-800` 会在深色下看不清；一律用 `text-muted` / `bg-surface` 等 token。
- **pnpm 缓存要落在 `<data>/`**（本机 `~/.npm` 只读）：`npm_config_cache` / `--store-dir` 指到工作区。

## 6. 后续（不在 S2）

- S8：设置页全量（消费 `config.items`，分类 / section / 条件显隐 / 搜索 / 保存条）。
- S11：WebChat 消息流、`Do something`、`QueueDock`、模型 / 思考浮层。
- S13：CI 重跑构建校验产物一致。

## 契约正文·外壳与 Dashboard（自 `v1.0.0-plan.md` §4.1 搬入，一字未改）

- **动手做 WebUI 之前，先看 `docs/process/assets/webui-2026-11-01/` 里的效果图（硬规则）**：
  效果图只定**整体骨架**（外壳、导航层级、大致分区），不要求逐像素复刻；
  **图里没画到的细节看已定契约；可以口述，不需要补图；不自行延伸；菜单结构见 `todolist` #11**。
- 拆成 **Dashboard**（运维后台）与 **WebChat**（对话界面）两部分；TUI 仍只作开发调试。
- **深浅色（2026-11-01 定）**：样式层必须同时具备浅色 / 深色两套 token，跟随系统
  （`prefers-color-scheme`），并同步给原生窗口底色（避免启动白闪）；浏览器与桌面 GUI
  （MyGO 的 system webview：WKWebView / WebView2 / WebKitGTK）共用同一套样式。
  **界面上的深浅切换入口 v1 暂时不做**（先跟随系统），后续版本再补。
- **"换肤式"整体风格主题 v1 不做**：所谓「主题切换」指整套外形风格切换（橘色主题、终端风主题那种），
  不是深浅色——深浅色保留，换肤以后再说。
- **主题色（2026-11-01 定，持久化 2026-11-03 定）**：用户可以选主题色——给一组预设；预设里**不放色环**，另设一个「自定义」
  入口可展开原生 `<input type="color">` 取色器（不自研取色器），允许任意自由色；自定义色旁边加一行小字
  提示（不弹警告，不阻止）。派生 hover / soft / 前景对比色由样式层自动算。
  **持久化 = 服务端状态 `<data>/state/ui.json`**（随 `<data>/` 备份、换浏览器不丢），**不进配置档**——
  主题色是前端偏好，不是后端行为。**默认色（2026-11-08 定）**：跟随系统深浅色；强调色默认
  **蓝 `#2563eb`（浅色）/ `#3b82f6`（深色）**，与现有 WebUI 主按钮一致。预设 6 色：
  蓝 / 青 / 绿 / 紫 / 橙 / 粉（浅色取 600 档、深色取 500 档），id 固定为
  `blue | cyan | green | purple | orange | pink`；自定义色是第 7 个入口。
- **前端技术栈**：**UnoCSS**（`presetWind3`，MIT）打样式，Alpine.js 补交互，
  pnpm 管依赖。页面仍是 Jinja 服务端渲染 + 静态 CSS，不引入 SPA。
  **2026-12-02 定（`S5.5`）**：从 Tailwind v4 + daisyUI 5 一次性迁移到 UnoCSS，不留兼容层；原因与施工细节见 `docs/process/v1/S5.5-webui-unocss.md`。
- **分层（2026-11-01 定，参考 AstrBot 做法）**：Node 工具链**只存在于仓库根的 `webui/`**，
  Python 包与 wheel 里不带 package.json / pnpm / node_modules：
  - `webui/`：前端源码（`uno.config.js`、`src/styles.css`、桌面适配层），自己的 package.json + lock；
  - 构建产物落进 `src/aris/webui/static/`，**产物提交入库**（`git diff` 可见）：目标是
    「`uv sync` 完就能跑」，不装 Node 也能开发、跑测试、起 WebUI；
  - `scripts/build-web.sh` 一条命令重建；CI 重跑构建并校验产物与源码一致（不一致就 FAIL）；
  - 防呆（产物入库的代价）：模板里**不许拼动态类名**（`text-{{x}}` 这种静态扫描扫不到），
    运行时由 JS 添加的类必须进 safelist；CSS 不 minify、头部写构建来源与版本，便于 diff 审阅；
    `.gitattributes` 标记为 generated，避免污染语言统计；
  - 文档站以后同样用 pnpm，纳入同一个 workspace（`docs/`），别各建一套；
  - GUI（MyGO webview）**复用同一套前端产物**，只做壳（标题栏、拖拽区、无地址栏假设），
    这样 WebUI 与 GUI 一起开发，不再两套样式。
- **CLI ≥ 前端（2026-11-01 定，含归属）**：**前端只有 WebUI / GUI / 未来手机端**；
  **CLI 属于后端**（和 `serve` 同一侧，直接读 `<data>/`、直接调模块），所以"CLI 能力 ≥ 前端"是架构必然，
  不是口号。日常操作以前端为主，CLI 用于诊断、脚本化与救援。
- **布局（2026-11-01 定，开发者草图）**：三段式响应式，不引入 SPA。
  - 桌面 / 平板（展开）：左侧竖向导航栏，顶部品牌名（Aris Project）+ **`Dashboard | Chat` 分段切换**
    （两个主视图在同一外壳里切换，WebChat 不是独立门户），中部「图标 + 文字」导航项，
    支持**分组折叠**（父项 chevron，子项缩进），底部固定区放外链（GitHub 等），
    右下角一个**折叠按钮**（`«`）；
  - **切到 Chat 时，导航项换成角色列表**（2026-11-03 定）：一行一个角色，
    头像位先留（头像功能 v1.x，见 §4.8），点角色即切到该角色的会话；
  - 桌面 / 平板（折叠）：收成**图标轨**（约 56 px，保留 Aris 图标），hover / 点击可展开回全宽；状态持久化；
  - 手机：默认收起，左上角汉堡按钮；展开为**覆盖内容的抽屉**（Full version），不挤压内容区。
- **观感（2026-11-01 定）**：可以借鉴 AstrBot Dashboard 的**机制**（三态主题、token 化、桌面桥），
  但**不能像它**——它是 Vue3 + Vuetify3 + 第三方会员模板（Sneat）的 Material 后台观感，
  WebUI 是用户第一眼看到的东西，撞脸会被指抄袭。
- 设置页：配置档切换 / 新建、分类筛选、搜索、**单套完整列表**（组内分 section、条件显隐）、
  字段说明、auto 语义、必填校验、恢复默认；条目卡片 = 名称 + 一句简述 + 右侧控件。
  **实验室 tab（2026-11-18 定）**：不是单独配置文件，而是合成 tab——任何配置项标
  `experimental=True`（元数据 bool 字段）就自动归到「实验室」tab 展示，原所属 tab 里也仍可见；
  不做独立 `lab.toml`。决策模型、思考链、版本检测等实验性开关都走这个标签。
  （开关 / 文本 / 数字 / 下拉 / 取色）；左下角在存在未保存改动时出现保存按钮（写入 TOML + 重载配置）；
  原始键名与所在 toml 文件由前端状态 `show_raw_keys`（`<data>/state/ui.json`）控制（普通卡片，默认关）。
  字段元数据由代码生成（见 §3.3），前端只消费。
