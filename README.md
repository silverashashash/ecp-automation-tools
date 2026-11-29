# ECP / ETP 本地一体工作台

面向招标代理业务，工作台将分标分包、评审模板、打分校验和通知书附件等七项工具集中在一个界面。办理业务时，FastAPI 服务和专用浏览器运行在操作人员的电脑上。顶栏可切换 ETP 外网、ETP 内网与 ECP 内外网，按采购类型和项目编号锁定项目。各工具右侧提供操作备忘录和运行日志。

本仓库为公开脱敏版，截图展示空工作区。操作线上项目需要相应站点的访问权限。

## 自动填报的实现原理

分标分配采用**浏览器辅助的业务接口自动化**。DrissionPage 管理本机专用 Chromium，操作人员在其中完成验证码或 UKey 登录，浏览器也参与站点要求的请求加密和响应解密。查询物料、提交分配和核对结果的 HTTP 请求由本机 Python 服务通过 `requests.Session` 发出。[浏览器会话](src/ecp_tools/integrations/browser/crypto_session.py) · [HTTP 客户端](src/ecp_tools/integrations/browser/encrypted_client.py)

1. **把 Excel 转成业务记录。** Python 用 openpyxl 读取需求表，按列名及其别名识别采购申请标识、目标分标和包号，生成物料分标表。[需求表解析](app_bundle/shared/demand_list_tools.py)
2. **匹配物料，预检归属。** 点「仅预检」时，React 将所选站点、项目编号和表格标识交给本机 FastAPI 服务。服务按采购申请标识查找物料，按分标名称定位目标。例如，表里要求把某条物料分到 A 标。程序将尚未分配的物料列入待办，跳过已在 A 标的物料，并把已在 B 标的物料记为冲突。未匹配的记录单独列出。[工作台操作入口](frontend/src/components/SubbidPanel.tsx)
3. **分批提交，逐条核验。** 点「确认分配」后，服务重新读取当前归属，将仍待分配的物料按目标分标分批提交。随后再次查询平台，把每条物料的实际归属与预期比对，将不一致的记录写入运行日志。[分标分配实现](app_bundle/modules/subbid_api.py)

常见的 Playwright 页面填表脚本需要定位输入框、选择下拉项并点击提交。本项目的分配流程直接处理物料和分标的对应关系，因此页面按钮换位置通常不影响分配。站点修改接口字段或分配规则时，需要更新对应的适配代码。

## 跨平台设计

- **macOS、Windows 和麒麟 ARM64** 共用浏览器里的 React 界面和本机 FastAPI 服务。macOS 可直接从源码启动，Windows 和麒麟 ARM64 各有 PyInstaller 打包配置。界面和工具模块放在外置的 `app_bundle/` 中，启动时加载。只要宿主接口和依赖兼容，同一份业务包就能更新三端。[业务包加载](apps/local_hub/bundle_loader.py)
- **ECP 和 ETP** 复用分标分配流程。表格解析按站点处理列名和采购申请编号格式，接口适配层处理请求参数差异，并在发出请求前检查浏览器会话与所选站点是否一致。[站点适配](app_bundle/shared/desktop_api.py)

## 本机工作台预览

从顶栏选择站点并登录，再点「检索并锁定项目」。切换工具时会自动带入已选项目。

![本机工作台首页，顶栏显示三个站点的会话状态，下方提供项目检索和分标分包入口](docs/images/workbench-overview-94782e9e68b0.png)

### 12 分标分包

![ETP 分标分包操作区，依次展示数据来源、生成与校验，以及分标分配的预检和确认按钮](docs/images/subbid-panel-115c059acf6c.png)

### 08 / 09 模板关联

![ECP 模板关联操作区，项目编号与文件均为空，开始关联按钮显示需先上传导入表并通过预检](docs/images/template-relation-panel-e0c06a045f4a.png)

## 工具与适用平台

| 编号 | 工具 | 适用平台 | 核心能力 |
| --- | --- | --- | --- |
| 12 | 分标分包 | ETP / ECP | 校验需求一览表、生成物料表、分标分配、自动分包和配置包。缺少包号时拦截整次自动分包，写入后读回核实。 |
| 13 | 模板查重 | ETP | 比较本地 Word 与线上已启用详评模板，生成差异报告，可将同一份 Word 转交 10 号工具新建模板。 |
| 10 | 新建详评模板 | ETP / ECP | Word 转要素 Excel，人工核对分值后预检并写入。部分写入失败时提示人工核查，ECP 支持指定适用单位 `orgId`。 |
| 08 / 09 | 模板关联 | ETP / ECP | 生成导入表、上传预检、确认关联评审模板、价格参数和权重，随后用「核对当前关联」只读检查结果。 |
| 03 | 打分模板校验 | 本机离线 | 生成客观分对照表，横向校验 ETP / ECP 专家打分，支持自定义总分分差阈值。 |
| 07 | 报表规则设置 | ETP / ECP | 按分标读取当前规则，单独或批量配置商务、技术平均分与六级排序，写入后自动回读。 |
| 11 | 上传通知书附件 | ETP / ECP | 从已生成的中标通知书导出映射表，批量上传、关联附件并逐条回查。 |

ETP 的分标分包、模板查重和新建详评模板已有实测记录。公开仓库另附离线测试，覆盖表头别名识别、站点配置隔离和包配置回读。ECP 的 Windows UKey 登录、线上写入和报表规则取值仍待现场核验。[需求表解析测试](tests/test_ecp_demand_workbook.py) · [站点适配测试](tests/test_ecp_site_parity.py)

## 从源码启动

在仓库根目录使用 uv 和 Python 3.12 或更高版本。仓库已包含本机版前端，macOS、Linux（含麒麟）和 Windows 可使用同一条命令启动。

```sh
uv run python -m apps.local_hub --open
```

首次启动时 uv 会同步依赖，随后浏览器打开 [本机工作台](http://127.0.0.1:18765)。如需更换端口，在命令末尾加 `--port 28765`。在终端按 `Ctrl+C` 可停止服务。

03 号可以离线处理 Excel。使用线上工具时，本机须能访问所选业务站点，并安装 Chrome 或 Chromium。ECP 登录还需要 Windows 上的 UKey 和配套中间件。

公开版将默认适用单位留空。使用「10 新建详评模板」时，可通过环境变量 `ETP_DEFAULT_ORG_ID` 和 `ECP_DEFAULT_ORG_ID` 分别配置两个站点的默认单位，ECP 也支持在表单中填写。

## 更新本机业务包

修改 `frontend/src/` 后，在 macOS 或 Linux 的仓库根目录执行以下命令。脚本会构建页面、清理并同步到 `app_bundle/web_dist/`，再输出 `dist/app_bundle_<版本>.zip`。

```sh
npm --prefix frontend ci
./scripts/pack-app-bundle.sh
```

只修改前端或 `app_bundle/` 内的业务模块、共享代码与清单时，只要宿主接口和依赖兼容，退出工作台后替换业务包并重启即可。如果修改了 `apps/`、`src/` 或宿主依赖，使用 Windows 或麒麟发行包的用户需更新同一提交构建的完整发行包。[Windows 打包配置](deploy/local-hub-windows.spec) · [麒麟 ARM64 打包配置](deploy/local-hub-kylin-arm64.spec)

## 本机数据

默认数据目录为 `~/ECPToolsData`，可通过 `ECP_TOOLS_DATA_ROOT` 更改。`app.db` 保存任务记录，`uploads/`、`tasks/`、`reports/`、`downloads/` 和 `logs/` 分别存放上传文件、任务文件、报告、下载文件和日志。专用浏览器的登录状态保存在操作人员本机。
