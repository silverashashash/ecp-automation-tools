#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"

HOST="${ECP_TOOLS_WEB_HOST:-127.0.0.1}"
PORT="${ECP_TOOLS_WEB_PORT:-18765}"

echo "Starting ECP/ETP Local-First Workbench at http://${HOST}:${PORT} ..."
exec uv run python -m apps.local_hub --host "${HOST}" --port "${PORT}" "$@"
