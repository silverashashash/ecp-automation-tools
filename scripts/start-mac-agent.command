#!/bin/zsh

set -u

script_dir="${0:A:h}"
project_root="${script_dir:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  echo "未找到 uv，请先在这台 Mac 安装 uv。"
  echo "按回车键关闭窗口。"
  read -r
  exit 1
fi

cd "$project_root" || exit 1
exec uv run ecp-mac-agent

