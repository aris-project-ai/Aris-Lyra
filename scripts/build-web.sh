#!/usr/bin/env bash
# 重建 WebUI 前端产物（AGENTS.md §4.1）。
#
# - 前端源码只在仓库根 webui/（Python 包与 wheel 不带 node_modules）
# - 产物写进 src/aris/webui/static/ 并提交入库（uv sync 完就能跑）
# - UnoCSS 静态扫描 Jinja 模板，所以模板路径要显式传给 CLI
#
# 产物：
#   src/aris/webui/static/app.css     UnoCSS（src/styles.css + templates/**/*.html）
#   src/aris/webui/static/alpine.js   Alpine.js（vendored，非 CDN）
#
# 用法：bash scripts/build-web.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND="$REPO_ROOT/webui"
STATIC="$REPO_ROOT/src/aris/webui/static"
TEMPLATES="$REPO_ROOT/src/aris/webui/templates"

if ! command -v pnpm >/dev/null 2>&1; then
    echo "需要 pnpm（Node 工具链只在仓库根 webui/ 使用）：corepack enable pnpm" >&2
    exit 1
fi

cd "$FRONTEND"
if [ ! -d node_modules ]; then
    echo "==> pnpm install"
    pnpm install --frozen-lockfile 2>/dev/null || pnpm install
fi

# --no-preflights：UnoCSS 的 preflight 会重置大量浏览器默认样式，与 styles.css 里的 reset 冲突；
# 我们只用 shortcuts / utilities，reset 自己写。
echo "==> unocss build -> $STATIC/app.css"
pnpm exec unocss \
    -c ./uno.config.js \
    --no-preflights \
    "./src/styles.css" \
    "$TEMPLATES/**/*.html" \
    -o "$STATIC/app.css"

echo "==> vendor alpine -> $STATIC/alpine.js"
{
    echo "/*! Alpine.js — vendored from node_modules/alpinejs/dist/cdn.min.js（见 webui/package.json） */"
    cat node_modules/alpinejs/dist/cdn.min.js
} > "$STATIC/alpine.js"

echo
echo "已生成 $STATIC/app.css 与 $STATIC/alpine.js（记得一起提交）"
