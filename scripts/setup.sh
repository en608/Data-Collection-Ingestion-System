#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WITH_CRAWL=false
if [[ $# -gt 1 ]]; then
  echo "用法：./scripts/setup.sh [--crawl]" >&2
  exit 2
fi
if [[ "${1:-}" == "--crawl" ]]; then
  WITH_CRAWL=true
elif [[ $# -gt 0 ]]; then
  echo "用法：./scripts/setup.sh [--crawl]" >&2
  exit 2
fi
command -v uv >/dev/null 2>&1 || { echo "缺少 uv，请先安装：https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }
command -v npm >/dev/null 2>&1 || { echo "缺少 Node.js/npm，请先安装 Node.js 22 LTS。" >&2; exit 1; }
if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  uv venv --python 3.12 "$ROOT/.venv"
fi
EXTRAS=dev
if [[ "$WITH_CRAWL" == true ]]; then EXTRAS=dev,crawl; fi
uv pip install --python "$ROOT/.venv/bin/python" -e "$ROOT/backend[$EXTRAS]"
if [[ "$WITH_CRAWL" == true ]]; then
  "$ROOT/.venv/bin/python" -m playwright install chromium
fi
cd "$ROOT/frontend"
if [[ -f package-lock.json ]]; then npm ci; else npm install; fi
echo "依赖安装完成。运行 ./scripts/start-dev.sh 启动知域。"
echo "采集、入库与回答需先按 README 配置 Tavily、RAGFlow rc3 Dataset 和生成模型，并使用 --crawl 安装抓取依赖。"
