#!/usr/bin/env bash
# 重建 WebUI 前端产物（AGENTS.md §4.1）。
#
# - 前端源码只在仓库根 webui/（Python 包与 wheel 不带 node_modules）
# - 产物写进 src/aris/webui/static/ 并提交入库（uv sync 完就能跑）
# - CSS 不 minify，头部带构建来源，方便 diff 审阅
#
# 产物：
#   src/aris/webui/static/app.css     Tailwind v4 + daisyUI 5
#   src/aris/webui/static/alpine.js   Alpine.js（vendored，非 CDN）
#
# 用法：bash scripts/build-web.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND="$REPO_ROOT/webui"
STATIC="$REPO_ROOT/src/aris/webui/static"

if ! command -v pnpm >/dev/null 2>&1; then
    echo "需要 pnpm（Node 工具链只在仓库根 webui/ 使用）：corepack enable pnpm" >&2
    exit 1
fi

cd "$FRONTEND"
if [ ! -d node_modules ]; then
    echo "==> pnpm install"
    pnpm install --frozen-lockfile 2>/dev/null || pnpm install
fi

echo "==> tailwind build -> $STATIC/app.css"
pnpm exec tailwindcss -i ./src/app.css -o "$STATIC/app.css" --minify=false

echo "==> vendor alpine -> $STATIC/alpine.js"
{
    echo "/*! Alpine.js — vendored from node_modules/alpinejs/dist/cdn.min.js（见 webui/package.json） */"
    cat node_modules/alpinejs/dist/cdn.min.js
} > "$STATIC/alpine.js"

echo
echo "已生成 $STATIC/app.css 与 $STATIC/alpine.js（记得一起提交）"
