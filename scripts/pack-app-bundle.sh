#!/usr/bin/env bash
# 构建并打包跨平台热更新业务包（Windows / 麒麟 ARM64 / Mac 通用）
# 后续改前端或增改 app_bundle/modules/ 时，只需运行本脚本并把生成的 zip 解压覆盖目标机上的 app_bundle/ 目录即可，无需重打 EXE 或麒麟底座。
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"

echo "1/3 构建 React 前端..."
(cd frontend && npm run build)

echo "2/3 同步到 app_bundle/web_dist/ ..."
rm -rf app_bundle/web_dist
mkdir -p app_bundle/web_dist
cp -R frontend/dist/. app_bundle/web_dist/

VERSION="$(python3 -c "import json; print(json.load(open('app_bundle/manifest.json'))['bundle_version'])")"
mkdir -p dist
OUT="dist/app_bundle_${VERSION}.zip"
rm -f "${OUT}"

echo "3/3 打包跨平台热更新包 ${OUT} ..."
zip -rq "${OUT}" app_bundle -x "**/__pycache__/*" "*.pyc" "**/.DS_Store"
ls -lh "${OUT}"
echo "完成！将该压缩包解压覆盖 Windows 或麒麟底座目录下的 app_bundle/ 即可生效。"
