#!/bin/zsh
set -eu

if command -v tailscale >/dev/null 2>&1; then
  tailscale_cmd="$(command -v tailscale)"
elif [[ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]]; then
  tailscale_cmd="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
else
  print -u2 "未找到 Tailscale，请先安装并连接。"
  exit 1
fi

tailscale_ip="$($tailscale_cmd ip -4 2>/dev/null | head -n 1)"
if [[ -z "$tailscale_ip" ]]; then
  print -u2 "未取得 Tailscale IPv4 地址，请先连接 Tailscale。"
  exit 1
fi

export ECP_TOOLS_WEB_HOST="$tailscale_ip"
print "启动地址：http://${tailscale_ip}:${ECP_TOOLS_WEB_PORT:-8765}"
exec uv run uvicorn apps.web.main:app \
  --host "$tailscale_ip" \
  --port "${ECP_TOOLS_WEB_PORT:-8765}"
