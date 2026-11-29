# S2 WebUI 外壳与样式管线

> 状态：进行中（2026-11-30 起；施工文档，完成后标「已完成」，`v1.0.0` 大体完成、`S14` 前再移入 `docs/archive/`）
> 契约：`docs/process/v1.0.0-plan.md` §4.1 + `docs/forAiDoc/WEBUI.md` §2/§3；TD 与设计图在 `docs/process/assets/webui-2026-11-01/`、`webui-2026-11-28/`
> 代码入口：`webui/`（前端源码）、`src/aris/webui/`（Jinja + 路由）、`scripts/build-web.sh`
> 事实查看：`aris web`、`bash scripts/build-web.sh`

## 1. 一句话

把旧 htmx + UnoCSS runtime 的后台换成 **Jinja SSR + Tailwind v4 + daisyUI 5 + Alpine** 的同一外壳：
Dashboard / WebChat 两个视图、三段式侧栏（全宽 / 图标轨 / 手机抽屉）、深浅色 + 强调色切换，
**产物提交入库**，不装 Node 也能跑。这一批只做壳 + 管线 + 原语，不做设置页全量（S8）、不做消息渲染（S11）。

## 2. 已定决策（2026-11-30）

| 决策 | 结论 |
|---|---|
| Alpine.js 何时引入 | **S2 就打包进产物**（vendored `static/alpine.js`），只用于导航折叠与抽屉 |
| 旧页面处理 | **全部保留、路由不变**，只换外壳与样式（工具类映射到 daisyUI token）；内容重写在 S6–S11 |
| 深浅色 | **做切换入口**（跟随系统 / 浅色 / 深色），偏好存 `<data>/state/ui.json` |
| CI 产物校验 | **S13 CD 时加**；S2 只提供 `scripts/build-web.sh`，此约定记在本文件防忘 |
| 前端源码位置 | 仓库根 `webui/`（Node 工具链只在这里，Python 包与 wheel 不带） |

## 3. 目录结构

```text
webui/                          # 新增：仓库根，仅前端源码
├── package.json                # tailwindcss / @tailwindcss/cli / daisyui / alpinejs
├── pnpm-lock.yaml
├── node_modules/               # gitignore
└── src/app.css                 # 样式入口（@import tailwindcss + @plugin daisyui + 主题 + 外壳类）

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

scripts/build-web.sh            # pnpm install（必要时）+ tailwind + vendor alpine
```

## 4. 任务与验收

- [x] 前端工具链：`webui/package.json` + `app.css` + `scripts/build-web.sh`（产物 app.css / alpine.js 入库）
- [x] 三段式外壳：桌面全宽、折叠图标轨、手机抽屉；`Dashboard | Chat` 分段；底部外链 + 折叠按钮
- [x] 主题：`aris-light` / `aris-dark` 两套 daisyUI 主题 + 6 预设强调色 + 自定义色；`POST /ui/theme` 写 `ui.json`
- [x] 三态原语 `_state_loading/_state_empty/_state_error` + 设置页原语 `_card/_field/_savebar`
- [x] `/chat` 空壳（No sessions + 空态 + 输入区壳）与 `/about`
- [x] 旧页面保留、工具类映射到 daisyUI token；`uno.js` 删除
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

- **Tailwind v4 不再用 `tailwind.config.js`**：主题用 CSS 里的 `@plugin "daisyui/theme"`；内容来源用 `@source`。
- **`@import "tailwindcss" source(none)` + `@source`** 才能精确指定模板目录（默认按 CSS 位置猜）。
- **不拼动态类名**：`text-{{ x }}` 扫不到；整词选择 `{{ 'text-success' if cond }}` 可以（候选是字面量）。
- **`x-cloak`**：Alpine 接管前要隐藏，避免抽屉闪一下。
- **daisyUI 语义色**不要在深色主题里配 `text-gray-800`（固定色不随主题变），一律用 `base-content` 等 token。
- **pnpm 缓存要落在 `<data>/`**（本机 `~/.npm` 只读）：`npm_config_cache` / `--store-dir` 指到工作区。

## 6. 后续（不在 S2）

- S8：设置页全量（消费 `config.items`，分类 / section / 条件显隐 / 搜索 / 保存条）。
- S11：WebChat 消息流、`Do something`、`QueueDock`、模型 / 思考浮层。
- S13：CI 重跑构建校验产物一致。
