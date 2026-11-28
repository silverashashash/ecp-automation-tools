# Windows & 麒麟 V10 SP1 ARM64 固定底座打包与免重打包热更新指南

## 1. 首次启用云端构建（只做一次）

将 `deploy/workflows/` 下的两份 GitHub Actions 工作流复制到 `.github/workflows/` 并推送到 GitHub：

```bash
cd <项目根目录>
cp deploy/workflows/build-local-hub-*.yml .github/workflows/
git add .
git commit -m "feat: local-first workbench and Windows/Kylin fixed base packaging"
git push origin main
```

随后在 GitHub 仓库的 **Actions** 页面手动触发（`workflow_dispatch`）：
* **`Build Local Hub (Windows onedir)`** → 下载 `ECPLocalHub_Windows.zip`（含 `ECPLocalHub.exe`、`_internal/`、`app_bundle/` 与 `启动本地工作台.bat`）。
* **`Build Local Hub (Kylin V10 SP1 ARM64)`** → 在 Debian Bullseye ARM64 容器中构建并自动校验 `GLIBC <= 2.31`，下载 `ECPLocalHub_Kylin_ARM64.tar.gz`（含 `ECPLocalHub`、`_internal/`、`app_bundle/` 与 `启动本地工作台.sh`）。

## 2. 日常迭代免重打包热更新（Windows / 麒麟 / Mac 全平台通用）

以后只要不新增带 C 扩展的新第三方库，**改前端界面、修 Bug、加新工具都不用再重打 EXE 或麒麟程序**：

```bash
cd <项目根目录>
./scripts/pack-app-bundle.sh
```

脚本会在 `dist/` 生成一个不到 1MB 的 `app_bundle_<版本>.zip`：
* **Windows**：解压覆盖 `ECPLocalHub_Windows\app_bundle\`，重启 `启动本地工作台.bat` 即可生效。
* **麒麟 ARM64**：解压覆盖 `ECPLocalHub_Kylin_ARM64/app_bundle/`，重启 `./启动本地工作台.sh` 即可生效（程序已自动探测 `/usr/bin/chromium-browser` 并自动启用 `--disable-gpu` 防止窗口无法输入）。
