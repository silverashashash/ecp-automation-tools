
# ECP / ETP 本地一体全栈工作台（Local-First）

面向国网招标代理业务的 **Local-First 本机一体全栈工作台**，采用「**固定运行底座 + 外置跨平台热更新业务包 (`app_bundle/`)**」架构：

- **纯本机独立运行（零 Tailscale 依赖）**：每台电脑（macOS / Windows / 国产麒麟 ARM64）直接在本地启动 FastAPI 中枢（默认 `http://127.0.0.1:18765`），同进程直连本机专用 Chrome 完成 UKey / 验证码登录与接口交互，适用于内网与离线现场环境。
- **跨平台热更新**：日常修改 UI 或业务逻辑后，只需打包替换外置 `app_bundle/` 目录，无需每次重打 Windows EXE 或麒麟 ARM64 安装包。
- **统一工作台界面**：支持顶栏全局锁定项目（站点 + 采购类型 + 项目编号）、三个常驻站点会话胶囊（`ETP 外网`、`ETP 内网`、`ECP 内外网`），以及全站统一的「左操作区 + 右侧可折叠备忘录与常驻运行日志」两栏布局。

## 界面预览

### 工作台总览与顶栏项目锁定
![工作台总览](docs/images/workbench-overview.png)

### 12 分标分包（五步全流程 + 读回核实）
![分标分包](docs/images/subbid-panel.png)

### 08 / 09 模板关联（预检、正式关联与只读核对）
![模板关联](docs/images/template-relation-panel.png)

## 已迁移工具清单

| 编号        | 工具名称           | 适用平台   | 状态                        | 核心能力                                                     |
| :---------- | :----------------- | :--------- | :-------------------------- | :----------------------------------------------------------- |
| **12**      | **分标分包**       | ETP / ECP  | ETP 已验证 · ECP 待现场验证 | 需求一览表导入校验、物料表生成、分标分配、自动分包（缺包号整次拦截）、包配置与写后读回核实 |
| **13**      | **模板查重**       | ETP        | 已验证                      | 本地 Word 与线上已启用详评模板差异对比，支持一键将 Word 接力至 10 号工具新建 |
| **10**      | **新建详评模板**   | ETP / ECP  | ETP 已验证 · ECP 待现场验证 | Word 转要素 Excel、人工核对分值后预检写入；保留部分写入护栏，支持 ECP 自定义 `orgId` |
| **08 / 09** | **模板关联**       | ETP / ECP  | ETP 已验证 · ECP 待现场验证 | 生成导入模板、上传预检、正式关联（模板/价格参数/权重）与只读「核对当前关联」（不提供清空关联） |
| **03**      | **打分模板校验**   | 纯本地离线 | 已验证                      | 零浏览器依赖，ETP/ECP 通用，支持客观分对照表生成、专家打分横向校验与自定义总分分差阈值 |
| **07**      | **报表规则设置**   | ETP / ECP  | ETP 已验证 · ECP 待现场验证 | 按分标读取现状、独立或批量配置商务/技术平均分与六级排序，写后自动回读核验 |
| **11**      | **上传通知书附件** | ETP / ECP  | ETP 已验证 · ECP 待现场验证 | 筛选「已生成」中标通知书导出映射表，批量上传附件、关联并逐条回查 |

## 快速开始

### 1. 安装依赖

```bash
uv sync

```

### 2. 启动本机工作台

默认地址 http://127.0.0.1:18765

```bash
# macOS / Linux（含麒麟）

./scripts/run-local-hub.sh --open

# Windows（PowerShell / CMD）
uv run python -m apps.local_hub --open
```

  如需临时更换端口：

```bash
# macOS / Linux
ECP_TOOLS_WEB_PORT=28765 ./scripts/run-local-hub.sh --open

# Windows
uv run python -m apps.local_hub --port 28765 --open

```



### 3. 停止服务

在运行服务的终端按 `Control+C`。



## 日常开发与热更新业务包

- 修改前端页面（`frontend/src/`）后重新构建并同步：

```bash
cd frontend && npm run build && cd ..
cp -R frontend/dist/. app_bundle/web_dist/
```

- 打包跨平台热更新业务包（输出至 `dist/app_bundle_<version>.zip`）：

```bash
./scripts/pack-app-bundle.sh
```

- Windows / 麒麟 ARM64 独立底座打包说明：见 `deploy/README-local-hub-packaging.md`。

## 数据目录与安全边界
默认运行数据位于 `~/ECPToolsData`（可通过 `ECP_TOOLS_DATA_ROOT` 修改），不进入 Git：

- `app.db`（本地任务记录）
- `uploads/`、`tasks/`、`reports/`、`downloads/`、`logs/`

所有浏览器登录态、Cookie、SM4 会话密钥与 UKey 均严格留在本机，不跨设备复制或上传。
提示：使用「10 新建详评模板」时，可通过环境变量 `ETP_DEFAULT_ORG_ID` / `ECP_DEFAULT_ORG_ID` 配置默认适用单位 ID，或在页面表单中直接填写。
