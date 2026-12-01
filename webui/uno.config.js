import {
  defineConfig,
  presetWind3,
  transformerDirectives,
  transformerVariantGroup,
} from 'unocss'

// Aris WebUI 的 UnoCSS 配置。
//
// - 颜色 token 全部指向 CSS 变量（见 src/styles.css）：深浅色与强调色只换变量，
//   类名不重写，所以模板里没有一处 `dark:` 前缀。
// - 模板只写语义类名（btn / card / badge …），语义由下面的 shortcuts 定义；
//   需要子选择器或 JS 状态的结构（侧栏、开关、正文排版）放 src/styles.css。
// - 扫描源由构建脚本以 glob 传给 @unocss/cli；content.filesystem 只给编辑器提示。

export default defineConfig({
  content: {
    filesystem: ['../src/aris/webui/templates/**/*.html'],
    pipeline: {
      // UnoCSS 默认不扫纯 .js；本项目模板是 .html，这里补上 .js 供将来用。
      include: [/\.(html|js|ts)$/],
    },
  },
  presets: [presetWind3({ dark: 'class' })],
  transformers: [transformerDirectives(), transformerVariantGroup()],
  theme: {
    colors: {
      bg: 'var(--bg)',
      surface: 'var(--surface)',
      'surface-2': 'var(--surface-2)',
      'surface-3': 'var(--surface-3)',
      line: 'var(--line)',
      'line-strong': 'var(--line-strong)',
      text: 'var(--text)',
      muted: 'var(--muted)',
      faint: 'var(--faint)',
      accent: 'var(--accent)',
      'on-accent': 'var(--accent-contrast)',
      success: 'var(--success)',
      warning: 'var(--warning)',
      danger: 'var(--danger)',
      info: 'var(--info)',
    },
    fontFamily: {
      sans: "'Inter', 'SF Pro Text', -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans SC', 'PingFang SC', 'Microsoft YaHei', sans-serif",
      mono: "'JetBrains Mono', 'SFMono-Regular', ui-monospace, Menlo, Consolas, monospace",
    },
    boxShadow: {
      card: 'var(--shadow-card)',
      pop: 'var(--shadow-pop)',
    },
  },
  // 注意：shortcut 名不能以 UnoCSS 变体前缀开头（hover- / focus- / link- / dark- /
  // active- / disabled- / print- / rtl- / svg- / all- / nth- / portrait- / children-）：
  // 顶层匹配会先拆变体，`hover-lift` 会被当成 hover 变体 + lift 工具类，什么都不生成。
  // 新增 shortcut 前先跑 tests/test_webui_shell.py 里的 shortcut 守卫。
  shortcuts: [
    // ---- 基础交互 ----
    ['ring-focus', 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg'],
    ['btn', 'inline-flex items-center justify-center gap-1.5 h-9 px-3.5 rounded-lg text-sm font-medium whitespace-nowrap transition-all duration-150 select-none ring-focus disabled:opacity-40 disabled:pointer-events-none'],
    ['btn-primary', 'btn bg-accent text-on-accent hover:brightness-110 active:scale-95 shadow-sm'],
    ['btn-ghost', 'btn text-muted hover:bg-surface-3 hover:text-text'],
    ['btn-soft', 'btn bg-surface-3 text-text hover:brightness-97'],
    ['btn-outline', 'btn border border-line text-text hover:bg-surface-2 hover:border-line-strong'],
    ['btn-danger', 'btn bg-danger-soft text-danger hover:bg-danger-soft-2'],
    ['btn-sm', 'h-8 px-2.5 rounded-md text-xs gap-1'],
    ['btn-xs', 'h-7 px-2 rounded-md text-[11px] gap-1'],
    ['btn-square', 'px-0 w-9'],
    ['btn-circle', 'px-0 w-9 rounded-full'],
    ['btn-block', 'w-full'],
    ['icon-btn', 'inline-flex h-8 w-8 items-center justify-center rounded-md text-muted transition-colors hover:bg-surface-3 hover:text-text ring-focus'],
    ['input', 'h-9 w-full rounded-lg border border-line bg-surface px-3 text-sm text-text placeholder:text-faint transition-colors focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent'],
    ['input-sm', 'h-8 px-2.5 rounded-md text-xs'],
    ['select', 'input cursor-pointer pr-8 appearance-none'],
    ['textarea', 'w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-text placeholder:text-faint transition-colors focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent'],
    ['card', 'rounded-2xl border border-line bg-surface shadow-card'],
    ['panel', 'card p-5'],
    ['card-lift', 'transition-all duration-200 hover:-translate-y-0.5 hover:shadow-pop'],
    // ---- 导航 / 标签 / 分段 ----
    ['nav-item', 'flex items-center gap-2.5 h-9 rounded-lg px-2.5 text-sm text-muted transition-colors hover:bg-surface-3 hover:text-text'],
    ['nav-item-active', 'bg-accent-soft text-accent font-medium hover:bg-accent-soft-2 hover:text-accent'],
    ['seg-btn', 'inline-flex h-7 flex-1 items-center justify-center gap-1.5 rounded-md text-xs font-medium text-muted transition-colors hover:text-text'],
    ['seg-active', 'bg-surface text-text shadow-sm ring-1 ring-line'],
    ['tabbar', 'flex items-center gap-1 overflow-x-auto'],
    ['tab', 'inline-flex items-center gap-1.5 h-8 px-3 rounded-md text-xs font-medium text-muted transition-colors hover:text-text hover:bg-surface-3 whitespace-nowrap'],
    ['tab-active', 'bg-surface text-text shadow-sm ring-1 ring-line'],
    ['badge', 'inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium leading-5'],
    ['badge-neutral', 'badge bg-surface-3 text-muted'],
    ['badge-success', 'badge bg-success-soft text-success'],
    ['badge-warning', 'badge bg-warning-soft text-warning'],
    ['badge-danger', 'badge bg-danger-soft text-danger'],
    ['badge-accent', 'badge bg-accent-soft text-accent'],
    ['chip', 'inline-flex items-center gap-1 rounded-full border border-line bg-surface-2 px-2.5 py-1 text-[11px] text-muted'],
    ['link', 'text-accent underline-offset-2 hover:underline'],
    ['muted-link', 'text-muted underline-offset-2 hover:text-text hover:underline'],
    // ---- 排版 ----
    ['page-title', 'text-2xl font-semibold tracking-tight text-text'],
    ['page-desc', 'mt-1 text-sm text-muted'],
    ['section-title', 'text-sm font-semibold text-text'],
    ['field-label', 'text-sm font-medium text-text'],
    ['field-desc', 'mt-0.5 text-xs text-muted'],
    ['code', 'rounded bg-surface-3 px-1.5 py-0.5 font-mono text-[12px] text-text'],
    ['kbd', 'inline-flex h-5 min-w-5 items-center justify-center rounded border border-line bg-surface-2 px-1 font-mono text-[10px] text-muted'],
    ['divider', 'h-px w-full bg-line'],
    ['stat-label', 'text-xs text-muted'],
    ['stat-value', 'mt-2 text-2xl font-semibold tracking-tight text-text'],
    // ---- 表单行 ----
    ['field', 'flex flex-wrap items-center justify-between gap-4 border-b border-line px-5 py-4 last:border-b-0'],
    // ---- 提示条 ----
    ['alert', 'flex items-start gap-2 rounded-xl border px-4 py-3 text-sm'],
    ['alert-error', 'alert border-transparent bg-danger-soft text-danger'],
    ['alert-warning', 'alert border-transparent bg-warning-soft text-warning'],
    ['alert-success', 'alert border-transparent bg-success-soft text-success'],
    // ---- 表格 ----
    ['table-head', 'bg-surface-2 text-[11px] font-medium uppercase tracking-wide text-faint'],
    ['row-hover', 'transition-colors hover:bg-surface-2'],
    // ---- 加载 ----
    ['loading', 'inline-block h-4 w-4 animate-spin rounded-full border-2 border-line-strong border-t-accent'],
    ['loading-sm', 'h-3.5 w-3.5 border-[1.5px]'],
  ],
  rules: [
    ['bg-accent-soft', { 'background-color': 'var(--accent-soft)' }],
    ['bg-accent-soft-2', { 'background-color': 'var(--accent-soft-2)' }],
    ['bg-success-soft', { 'background-color': 'var(--success-soft)' }],
    ['bg-warning-soft', { 'background-color': 'var(--warning-soft)' }],
    ['bg-danger-soft', { 'background-color': 'var(--danger-soft)' }],
    ['bg-danger-soft-2', { 'background-color': 'var(--danger-soft-2)' }],
    ['border-accent-line', { 'border-color': 'var(--accent-line)' }],
    ['shadow-accent', { 'box-shadow': '0 10px 30px -12px var(--accent-soft-2)' }],
    ['ring-accent-soft', { '--un-ring-color': 'var(--accent-line)' }],
    ['text-gradient', {
      'background-image': 'linear-gradient(120deg, var(--text) 10%, var(--accent) 90%)',
      '-webkit-background-clip': 'text',
      'background-clip': 'text',
      color: 'transparent',
    }],
    ['bg-grid', {
      'background-image':
        'linear-gradient(to right, var(--line) 1px, transparent 1px), linear-gradient(to bottom, var(--line) 1px, transparent 1px)',
      'background-size': '28px 28px',
    }],
  ],
  safelist: [],
})
