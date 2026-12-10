#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  echo "缺少 Python 环境，请先运行 ./scripts/setup.sh。" >&2
  exit 1
fi
if [[ ! -d "$ROOT/frontend/node_modules" ]]; then
  echo "缺少前端依赖，请先运行 ./scripts/setup.sh。" >&2
  exit 1
fi
exec "$ROOT/.venv/bin/python" "$ROOT/scripts/dev.py"
